from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_POST, require_GET
from django.core.paginator import Paginator
from django.db.models import Count, Avg, Sum, Q, Max
from django.utils import timezone
from django.utils.timesince import timesince
from django.urls import reverse
import json
import random
import os
import re
from datetime import timedelta

from django.core.validators import validate_email
from django.core.exceptions import ValidationError

from teachers.models import (
    Course, Module, ModuleItem, Lesson, Exercise, ExerciseItem,
    Test, TestQuestion, TestAnswer, Video, Material, MaterialCategory, TeacherMaterial
)
from .models import (
    StudentProfile, CourseEnrollment, ItemProgress, TestAttempt,
    TestAnswerSubmission, ExerciseAttempt, ExerciseItemAttempt,
    VideoProgress, Achievement, StudentAchievement, Notification,
    SecurityViolation, SpeakingRecording
)
from .signals import check_all_achievements
from vocabulary.services import add_words_to_user_vocabulary
from users.models import CustomUser

from private_courses import services as review_services

from django.core.files.storage import default_storage
from django.core.files.base import ContentFile


def get_or_create_student_profile(user):
    profile, created = StudentProfile.objects.get_or_create(user=user)
    return profile


@login_required
def dashboard(request):
    profile = get_or_create_student_profile(request.user)
    
    enrollments = CourseEnrollment.objects.filter(
        student=request.user,
        status='active'
    ).select_related('course').order_by('-last_accessed', '-enrolled_at')[:5]
    
    profile.update_streak()
    check_all_achievements(request.user)
    
    recent_achievements = StudentAchievement.objects.filter(
        student=request.user
    ).select_related('achievement').order_by('-earned_at')[:5]
    
    notifications = Notification.objects.filter(
        user=request.user,
        is_read=False
    ).order_by('-created_at')[:5]
    
    today = timezone.now().date()
    
    completed_items_today = ItemProgress.objects.filter(
        enrollment__student=request.user,
        completed_at__date=today,
        is_completed=True
    )
    
    daily_xp = 0
    for item in completed_items_today:
        if item.module_item.item_type == 'lesson':
            daily_xp += 10
        elif item.module_item.item_type == 'exercise':
            daily_xp += 15
        elif item.module_item.item_type == 'test':
            daily_xp += 20
        elif item.module_item.item_type == 'video':
            daily_xp += 5
        elif item.module_item.item_type == 'material':
            daily_xp += 5
    
    courses_in_progress = CourseEnrollment.objects.filter(
        student=request.user,
        status='active'
    ).count()
    
    achievements_count = StudentAchievement.objects.filter(
        student=request.user
    ).count()
    
    stats = {
        'level': profile.get_level(),
        'xp_points': profile.xp_points,
        'current_level_xp': profile.get_current_level_xp(),
        'xp_for_next_level': profile.get_xp_for_next_level(),
        'streak_days': profile.streak_days,
        'achievements_count': achievements_count,
        'courses_in_progress': courses_in_progress,
        'daily_xp': daily_xp,
    }
    
    show_onboarding = not profile.has_seen_tour
    
    context = {
        'profile': profile,
        'enrollments': enrollments,
        'recent_achievements': recent_achievements,
        'notifications': notifications,
        'stats': stats,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
        'show_onboarding': show_onboarding,
    }
    return render(request, 'students/dashboard.html', context)


@login_required
@require_POST
def complete_onboarding(request):
    profile = get_or_create_student_profile(request.user)
    if not profile.has_seen_tour:
        profile.has_seen_tour = True
        profile.save(update_fields=['has_seen_tour'])
    return JsonResponse({'success': True})


@login_required
def course_catalog(request):
    courses = Course.objects.filter(
        is_published=True,
        visibility='public'
    ).order_by('-created_at')
    
    search = request.GET.get('search', '').strip()
    if search:
        courses = courses.filter(
            Q(title__icontains=search) |
            Q(description__icontains=search)
        )
    
    enrolled_ids = CourseEnrollment.objects.filter(
        student=request.user
    ).values_list('course_id', flat=True)
    
    paginator = Paginator(courses, 12)
    page = request.GET.get('page')
    courses = paginator.get_page(page)
    
    context = {
        'courses': courses,
        'enrolled_ids': list(enrolled_ids),
        'search': search,
    }
    return render(request, 'students/course_catalog.html', context)


@login_required
def course_enroll(request, pk):
    course = get_object_or_404(Course, pk=pk, is_published=True)
    
    if CourseEnrollment.objects.filter(student=request.user, course=course).exists():
        messages.info(request, 'Вы уже записаны на этот курс!')
        return redirect('students:course_detail', pk=pk)
    
    if course.visibility == 'private':
        # Приватные курсы недоступны по прямой ссылке — только по коду
        # через course_join_by_code. Молча уводим на дашборд.
        return redirect('students:dashboard')
    
    CourseEnrollment.objects.create(
        student=request.user,
        course=course
    )
    
    messages.success(request, f'Вы успешно записались на курс "{course.title}"!')
    return redirect('students:course_detail', pk=pk)


@login_required
def course_enter_code(request, pk):
    """Страницы «введите код для этого курса» больше нет.

    Приватный курс нельзя открыть по прямой ссылке: если студент уже
    записан — ведём в курс, иначе молча редиректим на дашборд.
    Запись по коду — только через общую форму course_join_by_code.
    """
    if CourseEnrollment.objects.filter(student=request.user, course_id=pk).exists():
        return redirect('students:course_detail', pk=pk)
    return redirect('students:dashboard')


@login_required
def course_join_by_code(request):
    if request.method == 'POST':
        code = request.POST.get('access_code', '').strip().upper()
        
        try:
            course = Course.objects.get(
                access_code=code,
                is_published=True,
                visibility='private'
            )
            
            if CourseEnrollment.objects.filter(student=request.user, course=course).exists():
                messages.info(request, 'Вы уже записаны на этот курс!')
            else:
                CourseEnrollment.objects.create(
                    student=request.user,
                    course=course
                )
                messages.success(request, f'Вы успешно записались на курс "{course.title}"!')
            
            return redirect('students:course_detail', pk=course.pk)
            
        except Course.DoesNotExist:
            messages.error(request, 'Курс с таким кодом не найден!')
    
    context = {}
    return render(request, 'students/course_join_by_code.html', context)


@login_required
def my_courses(request):
    enrollments = CourseEnrollment.objects.filter(
        student=request.user
    ).select_related('course').order_by('-last_accessed', '-enrolled_at')
    
    status = request.GET.get('status', '')
    if status:
        enrollments = enrollments.filter(status=status)
    
    paginator = Paginator(enrollments, 12)
    page = request.GET.get('page')
    enrollments = paginator.get_page(page)
    
    context = {
        'enrollments': enrollments,
        'status_filter': status,
    }
    return render(request, 'students/my_courses.html', context)


@login_required
def course_detail(request, pk):
    course = get_object_or_404(Course, pk=pk, is_published=True)
    
    enrollment = CourseEnrollment.objects.filter(
        student=request.user,
        course=course
    ).first()
    
    if not enrollment:
        if course.visibility == 'private':
            # Чужая ссылка на приватный курс — молча на дашборд,
            # без страниц «этот курс приватный».
            return redirect('students:dashboard')
        context = {
            'course': course,
        }
        return render(request, 'students/course_preview.html', context)
    
    enrollment.last_accessed = timezone.now()
    enrollment.save(update_fields=['last_accessed'])
    
    modules = course.modules.prefetch_related('items').order_by('order')
    
    progress_dict = {}
    for progress in ItemProgress.objects.filter(enrollment=enrollment):
        progress_dict[progress.module_item_id] = progress
    
    context = {
        'course': course,
        'enrollment': enrollment,
        'modules': modules,
        'progress_dict': progress_dict,
    }
    return render(request, 'students/course_detail.html', context)


@login_required
def course_learn(request, pk):
    course = get_object_or_404(Course, pk=pk, is_published=True)
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=course
    )
    
    enrollment.last_accessed = timezone.now()
    enrollment.save(update_fields=['last_accessed'])

    # --- Сессии (занятия в стиле Duolingo): если студент проходит сессию,
    # автоматически отправляем его на следующий шаг (или на поздравление)
    from . import views_sessions
    session_redirect = views_sessions.get_active_session_redirect(request, course, enrollment)
    if session_redirect is not None:
        return session_redirect
    active_session_banner = views_sessions.get_active_session_banner(request, course, enrollment)

    progress_dict = {}
    for progress in ItemProgress.objects.filter(enrollment=enrollment):
        progress_dict[progress.module_item_id] = progress
    
    try:
        review_status_map = review_services.build_review_status_map(enrollment)
    except Exception as e:
        print(f"⚠️ review_services error: {e}")
        review_status_map = {}
    
    # Блок live_lesson удалён: новая плашка в course_learn.html
    # (live_lessons/includes/course_live_banner.html) самодостаточна —
    # она сама запрашивает статус урока через API и обновляется каждые 30 сек.
    
    modules = course.modules.order_by('order')
    
    modules_data = []
    
    # Блокировки считает enrollment: учитывает unlock_mode курса
    # («по порядку» / «по модулям» / «всё открыто») и флаг
    # is_always_open у отдельных элементов.
    locked_item_ids = enrollment.get_locked_item_ids()
    
    for module in modules:
        items = module.items.all().order_by('order')

        module_items = []       # элементы ВНЕ сессий — отдельные карточки, как раньше
        session_map = {}        # session_id -> накопитель данных сессии
        all_items_flat = []     # все элементы модуля (для счётчиков прогресса)

        for item in items:
            progress = progress_dict.get(item.id)
            is_completed = progress and progress.is_completed
            is_started = progress and progress.started_at is not None
            
            review_info = review_status_map.get(item.id)
            review_status = review_info.get('status') if review_info else None
            
            is_locked = item.id in locked_item_ids
            
            item_type = item.item_type
            type_display = item.get_item_type_display()
            
            item_data = {
                'id': item.id,
                'title': item.title,
                'item_type': item_type,
                'type_display': type_display,
                'order': item.order,
                'is_completed': is_completed,
                'is_started': is_started,
                'is_locked': is_locked,
                'is_always_open': getattr(item, 'is_always_open', False),
                'points': item.get_points() if hasattr(item, 'get_points') else 10,
                'review_status': review_status,
            }
            all_items_flat.append(item_data)

            session_id = getattr(item, 'session_id', None)
            if session_id:
                bucket = session_map.get(session_id)
                if bucket is None:
                    session_obj = item.session
                    bucket = {
                        'kind': 'session',
                        'id': session_obj.pk,
                        'title': session_obj.title,
                        'description': session_obj.description,
                        'icon': session_obj.icon,
                        'order': item.order,  # позиция на дорожке = первый её элемент
                        'items': [],
                    }
                    session_map[session_id] = bucket
                bucket['items'].append(item_data)
            else:
                item_data['kind'] = 'item'
                module_items.append(item_data)

        # Считаем агрегаты сессий: завершено шагов, доступность, XP
        session_entries = []
        for bucket in session_map.values():
            s_items = bucket['items']
            s_completed = sum(1 for i in s_items if i['is_completed'])
            bucket['items_count'] = len(s_items)
            bucket['completed_count'] = s_completed
            bucket['is_completed'] = s_completed == len(s_items) and len(s_items) > 0
            bucket['is_started'] = s_completed > 0 or any(i['is_started'] for i in s_items)
            # Сессия открыта, если открыт её первый незавершённый шаг
            next_step = next((i for i in s_items if not i['is_completed']), None)
            bucket['is_locked'] = bool(next_step and next_step['is_locked'])
            bucket['total_xp'] = sum(i['points'] for i in s_items)
            bucket['percent'] = int(s_completed / len(s_items) * 100) if s_items else 0
            session_entries.append(bucket)

        # Дорожка модуля: сессии и одиночные элементы вперемешку, по order
        track = sorted(module_items + session_entries, key=lambda e: e['order'])

        completed_count = sum(1 for i in all_items_flat if i['is_completed'])

        modules_data.append({
            'id': module.id,
            'title': module.title,
            'order': module.order,
            'items': all_items_flat,      # для счётчиков и current_item
            'track': track,               # для отрисовки дорожки
            'items_count': len(all_items_flat),
            'completed_count': completed_count,
            'description': getattr(module, 'description', ''),
        })
    
    current_item = None
    for module in modules_data:
        for item in module['items']:
            if not item['is_locked'] and not item['is_completed']:
                current_item = item
                break
        if current_item:
            break
    
    total_items = sum(m['items_count'] for m in modules_data)
    completed_items = sum(m['completed_count'] for m in modules_data)
    progress_percent = int((completed_items / total_items * 100)) if total_items > 0 else 0
    
    is_course_completed = all(
        item['is_completed'] 
        for module in modules_data 
        for item in module['items']
    ) if modules_data else False
    
    button_text = "НАЧАТЬ"
    if current_item:
        type_map = {
            'video': 'СМОТРЕТЬ ВИДЕО',
            'test': 'ПРОЙТИ ТЕСТ',
            'exercise': 'ВЫПОЛНИТЬ УПРАЖНЕНИЕ',
            'lesson': 'ЧИТАТЬ УРОК',
            'material': 'ОТКРЫТЬ МАТЕРИАЛ'
        }
        button_text = type_map.get(current_item['item_type'], "НАЧАТЬ")
    
    unlock_mode = getattr(course, 'unlock_mode', 'sequential')
    unlock_mode_labels = {
        'sequential': 'По порядку',
        'module': 'Свободно внутри модуля',
        'free': 'Свободный порядок',
    }

    context = {
        'course': course,
        'enrollment': enrollment,
        'modules': modules_data,
        'current_item': current_item,
        'button_text': button_text,
        'progress_percent': progress_percent,
        'total_items': total_items,
        'completed_items': completed_items,
        'is_completed': is_course_completed,
        'unlock_mode': unlock_mode,
        'unlock_mode_label': unlock_mode_labels.get(unlock_mode, 'По порядку'),
    }
    return render(request, 'students/course_learn.html', context)


@login_required
def item_start(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk)
    
    routes = {
        'lesson': 'students:lesson_view',
        'exercise': 'students:exercise_start',
        'test': 'students:test_start',
        'video': 'students:video_watch',
        'material': 'students:material_view',
    }
    
    if item.item_type in routes:
        return redirect(routes[item.item_type], pk=pk)
    
    return redirect('students:dashboard')


@login_required
def lesson_view(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='lesson')
    lesson = item.lesson
    
    if not lesson:
        messages.error(request, 'Урок не найден!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие уроки!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    progress, created = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    if created or not progress.started_at:
        progress.started_at = timezone.now()
        progress.save(update_fields=['started_at'])
    
    context = {
        'item': item,
        'lesson': lesson,
        'enrollment': enrollment,
        'progress': progress,
    }
    return render(request, 'students/lesson_view.html', context)


@login_required
@require_POST
def lesson_complete(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='lesson')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    progress, _ = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    progress.mark_completed(score=100)
    messages.success(request, 'Урок завершен!')
    
    from . import views_sessions
    next_item = views_sessions.get_next_item_after(request, enrollment, item)
    if next_item:
        return redirect('students:item_start', pk=next_item.pk)
    
    # Если это был последний шаг активной сессии, course_learn
    # автоматически отправит на экран поздравления
    return redirect('students:course_learn', pk=item.module.course.pk)


@login_required
def exercise_start(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='exercise')
    exercise = item.exercise
    
    if not exercise:
        messages.error(request, 'Упражнение не найдено!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    try:
        if review_services.requires_manual_review(item):
            last_sub = review_services.latest_submission(enrollment, item)
            if last_sub:
                if last_sub.is_pending:
                    messages.warning(request, 'Это задание уже отправлено на проверку. Дождитесь ответа преподавателя.')
                    return redirect('students:course_learn', pk=item.module.course.pk)
                if last_sub.is_approved:
                    messages.info(request, 'Это задание уже зачтено!')
                    return redirect('students:course_learn', pk=item.module.course.pk)
                if last_sub.is_rejected and not last_sub.retry_allowed:
                    messages.warning(request, 'Задание не зачтено. Преподаватель пока не разрешил повторную попытку.')
                    return redirect('students:course_learn', pk=item.module.course.pk)
    except Exception as e:
        print(f"⚠️ review_services error: {e}")
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие элементы!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    add_words_to_user_vocabulary(request.user, exercise)
    
    progress, created = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    if created or not progress.started_at:
        progress.started_at = timezone.now()
        progress.save(update_fields=['started_at'])
    
    config = exercise.get_config()
    items = exercise.items.all().order_by('order')
    
    if config.get('shuffle', False):
        items = list(items)
        random.shuffle(items)
    
    if exercise.exercise_type == 'speaking':
        phrases = config.get('phrases', [])
        context = {
            'item': item,
            'exercise': exercise,
            'phrases': phrases,
            'enrollment': enrollment,
            'progress': progress,
            'config': config,
        }
        return render(request, 'students/exercise_speaking.html', context)
    
    context = {
        'item': item,
        'exercise': exercise,
        'exercise_items': items,
        'enrollment': enrollment,
        'progress': progress,
        'config': config,
    }
    
    template_name = f'students/exercise_{exercise.exercise_type}.html'
    return render(request, template_name, context)


@login_required
@require_POST
def exercise_submit(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='exercise')
    exercise = item.exercise

    if not exercise:
        return JsonResponse({'success': False, 'error': 'Упражнение не найдено'}, status=404)

    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )

    # SECURITY FIX: те же проверки доступа, что и в exercise_start —
    # иначе заблокированные/уже зачтённые задания можно сдавать напрямую POST-ом.
    try:
        if review_services.requires_manual_review(item):
            last_sub = review_services.latest_submission(enrollment, item)
            if last_sub:
                if last_sub.is_pending:
                    return JsonResponse({
                        'success': False,
                        'error': 'Это задание уже отправлено на проверку. Дождитесь ответа преподавателя.'
                    }, status=403)
                if last_sub.is_approved:
                    return JsonResponse({'success': False, 'error': 'Это задание уже зачтено!'}, status=403)
                if last_sub.is_rejected and not last_sub.retry_allowed:
                    return JsonResponse({
                        'success': False,
                        'error': 'Преподаватель пока не разрешил повторную попытку.'
                    }, status=403)
    except Exception as e:
        print(f"⚠️ review_services error: {e}")

    if not enrollment.can_access_item(item):
        return JsonResponse({
            'success': False,
            'error': 'Сначала завершите предыдущие элементы!'
        }, status=403)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        data = {}

    answers = data.get('answers', [])

    config = exercise.get_config()
    exercise_type = exercise.exercise_type

    # SECURITY FIX: поле `score` от клиента больше не принимается.
    # Оценка ВСЕГДА считается на сервере по присланным ответам.
    if exercise_type == 'listening':
        questions = config.get('questions', [])
        max_score = len(questions) if questions else 1
    elif exercise_type == 'word_scramble':
        words = config.get('words', [])
        max_score = len(words) or 1
    elif exercise_type in ('sentence_builder', 'fill_blanks'):
        max_score = len(config.get('sentences', [])) or 1
    elif exercise_type == 'matching':
        max_score = len(config.get('pairs', [])) or 1
    elif exercise_type == 'flashcards':
        max_score = len(config.get('cards', [])) or 1
    else:
        max_score = exercise.items.count() or 1

    attempt = ExerciseAttempt.objects.create(
        student=request.user,
        exercise=exercise,
        enrollment=enrollment,
        max_score=max_score
    )

    correct_count = 0

    if exercise_type == 'listening':
        questions = config.get('questions', [])

        for answer_data in answers:
            item_id = answer_data.get('item_id')
            user_answer = answer_data.get('answer', [])

            if isinstance(item_id, int) and 0 <= item_id < len(questions):
                question = questions[item_id]

                correct_answers = []
                for i, ans in enumerate(question.get('answers', [])):
                    if ans.get('correct') in (True, 'true', 'True'):
                        correct_answers.append(i)

                if not correct_answers:
                    continue

                if isinstance(user_answer, list):
                    user_set = set(str(x) for x in user_answer)
                    correct_set = set(str(x) for x in correct_answers)
                    if user_set == correct_set:
                        correct_count += 1
                elif isinstance(user_answer, str):
                    if user_answer.strip().lower() == str(correct_answers[0]).strip().lower():
                        correct_count += 1
                elif isinstance(user_answer, (int, float)):
                    if user_answer == correct_answers[0]:
                        correct_count += 1
    elif exercise_type == 'word_scramble':
        # SECURITY FIX: слова проверяются на сервере по config,
        # вместо принятия готового `score: 100` от клиента.
        words = config.get('words', [])
        seen_indexes = set()
        for answer_data in answers:
            idx = answer_data.get('index')
            user_word = str(answer_data.get('word', '')).strip().lower()
            if isinstance(idx, int) and 0 <= idx < len(words) and idx not in seen_indexes:
                seen_indexes.add(idx)
                correct_word = str(words[idx].get('word', '')).strip().lower()
                if user_word and user_word == correct_word:
                    correct_count += 1
    elif exercise_type == 'sentence_builder':
        # SECURITY FIX: собранные предложения проверяются на сервере по config
        sentences = config.get('sentences', [])
        seen_indexes = set()
        for answer_data in answers:
            idx = answer_data.get('index')
            user_sentence = ' '.join(str(answer_data.get('sentence', '')).split()).strip().lower()
            if isinstance(idx, int) and 0 <= idx < len(sentences) and idx not in seen_indexes:
                seen_indexes.add(idx)
                correct_sentence = ' '.join(str(sentences[idx].get('text', '')).split()).strip().lower()
                if user_sentence and user_sentence == correct_sentence:
                    correct_count += 1
    elif exercise_type == 'fill_blanks':
        # SECURITY FIX: пропуски проверяются на сервере по config
        # (sentence.answer может содержать несколько вариантов через запятую)
        sentences = config.get('sentences', [])
        seen_indexes = set()
        for answer_data in answers:
            idx = answer_data.get('index')
            user_answer = str(answer_data.get('answer', '')).strip().lower()
            if isinstance(idx, int) and 0 <= idx < len(sentences) and idx not in seen_indexes:
                seen_indexes.add(idx)
                variants = [
                    v.strip().lower()
                    for v in str(sentences[idx].get('answer', '')).split(',')
                    if v.strip()
                ]
                if user_answer and user_answer in variants:
                    correct_count += 1
    elif exercise_type == 'matching':
        # SECURITY FIX: пары проверяются на сервере по config
        pairs = config.get('pairs', [])
        seen_indexes = set()
        for answer_data in answers:
            idx = answer_data.get('index')
            user_right = str(answer_data.get('right', '')).strip().lower()
            if isinstance(idx, int) and 0 <= idx < len(pairs) and idx not in seen_indexes:
                seen_indexes.add(idx)
                correct_right = str(pairs[idx].get('right', '')).strip().lower()
                if user_right and user_right == correct_right:
                    correct_count += 1
    elif exercise_type == 'flashcards':
        # Флеш-карточки — самостоятельное изучение без проверяемых ответов:
        # факт отправки означает завершение, засчитываем полный балл
        correct_count = max_score
    else:
        for answer_data in answers:
            item_id = answer_data.get('item_id')
            user_answer = answer_data.get('answer', '')

            if item_id:
                try:
                    exercise_item = ExerciseItem.objects.get(pk=item_id, exercise=exercise)
                    item_attempt = ExerciseItemAttempt.objects.create(
                        attempt=attempt,
                        exercise_item=exercise_item,
                        user_answer=str(user_answer)
                    )
                    if item_attempt.check_answer():
                        correct_count += 1
                except ExerciseItem.DoesNotExist:
                    continue

    attempt.score = correct_count
    attempt.percentage = int((correct_count / max_score * 100)) if max_score > 0 else 0
    
    attempt.completed_at = timezone.now()
    attempt.save(update_fields=['score', 'percentage', 'completed_at'])
    
    try:
        if review_services.requires_manual_review(item):
            review_services.submit_for_review(
                enrollment=enrollment,
                module_item=item,
                student=request.user,
                auto_score=attempt.percentage,
                exercise_attempt=attempt,
                student_answers=answers,
            )
            return JsonResponse({
                'success': True,
                'pending_review': True,
                'score': attempt.score,
                'total': attempt.max_score,
                'percentage': attempt.percentage,
                'message': 'Решение отправлено преподавателю на проверку.',
            })
    except Exception as e:
        print(f"⚠️ review_services error: {e}")

    progress, _ = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item,
    )
    progress.mark_completed(score=attempt.percentage)

    return JsonResponse({
        'success': True,
        'pending_review': False,
        'score': attempt.score,
        'total': attempt.max_score,
        'percentage': attempt.percentage,
    })


@login_required
@require_POST
def speaking_submit(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='exercise')
    exercise = item.exercise
    
    if not exercise or exercise.exercise_type != 'speaking':
        return JsonResponse({'success': False, 'error': 'Неверный тип упражнения'}, status=400)
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    try:
        if review_services.requires_manual_review(item):
            last_sub = review_services.latest_submission(enrollment, item)
            if last_sub and last_sub.is_pending:
                return JsonResponse({
                    'success': False,
                    'error': 'Это задание уже отправлено на проверку. Дождитесь ответа преподавателя.'
                }, status=400)
            if last_sub and last_sub.is_approved:
                return JsonResponse({
                    'success': False,
                    'error': 'Это задание уже зачтено!'
                }, status=400)
    except Exception as e:
        print(f"⚠️ review_services error: {e}")
    
    if not enrollment.can_access_item(item):
        return JsonResponse({
            'success': False,
            'error': 'Сначала завершите предыдущие элементы!'
        }, status=400)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        data = {}
    
    recordings = data.get('recordings', [])
    
    if not recordings:
        return JsonResponse({
            'success': False,
            'error': 'Нет записей для отправки'
        }, status=400)
    
    config = exercise.get_config()
    phrases = config.get('phrases', [])
    max_score = len(phrases) or 1
    
    attempt = ExerciseAttempt.objects.create(
        student=request.user,
        exercise=exercise,
        enrollment=enrollment,
        max_score=max_score,
        started_at=timezone.now(),
        completed_at=timezone.now(),
        percentage=0,
    )
    
    # SECURITY FIX: принимаем только файлы, которые этот студент сам загрузил
    # через speaking_upload_audio (папка students/speaking/<user_id>/).
    # Иначе можно подставить путь к чужой записи или любому файлу в MEDIA.
    allowed_prefix = f"students/speaking/{request.user.id}/"

    saved_count = 0
    for rec in recordings:
        phrase_index = rec.get('index', 0)
        phrase_text = rec.get('text', '')
        file_path = str(rec.get('file_path', ''))

        if (
            not file_path
            or '..' in file_path
            or not file_path.startswith(allowed_prefix)
            or not default_storage.exists(file_path)
        ):
            continue

        SpeakingRecording.objects.create(
            attempt=attempt,
            order=phrase_index,
            phrase_text=phrase_text,
            audio=file_path,
        )
        saved_count += 1
    
    if saved_count == 0:
        attempt.delete()
        return JsonResponse({
            'success': False,
            'error': 'Не удалось сохранить аудиозаписи'
        }, status=400)
    
    percentage = int((saved_count / len(phrases)) * 100) if phrases else 100
    attempt.percentage = percentage
    attempt.save(update_fields=['percentage'])
    
    try:
        review_services.submit_for_review(
            enrollment=enrollment,
            module_item=item,
            student=request.user,
            auto_score=percentage,
            exercise_attempt=attempt,
            student_answers={'recordings': recordings},
        )
    except Exception as e:
        print(f"⚠️ review_services error: {e}")
    
    return JsonResponse({
        'success': True,
        'pending_review': True,
        'percentage': percentage,
        'message': 'Аудиозаписи отправлены на проверку преподавателю.',
    })


@login_required
@require_POST
def speaking_upload_audio(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='exercise')
    exercise = item.exercise
    
    if not exercise or exercise.exercise_type != 'speaking':
        return JsonResponse({'success': False, 'error': 'Неверный тип упражнения'}, status=400)

    # SECURITY FIX: загружать аудио может только студент, записанный на курс
    if not CourseEnrollment.objects.filter(
        student=request.user,
        course=item.module.course
    ).exists():
        return JsonResponse({'success': False, 'error': 'Вы не записаны на этот курс'}, status=403)

    if not request.FILES.get('audio'):
        return JsonResponse({'success': False, 'error': 'Файл не выбран'}, status=400)
    
    audio_file = request.FILES['audio']
    
    file_ext = audio_file.name.split('.')[-1].lower()
    allowed_extensions = ['mp3', 'wav', 'ogg', 'webm', 'm4a']
    if file_ext not in allowed_extensions:
        return JsonResponse({
            'success': False,
            'error': f'Неподдерживаемый формат. Разрешены: {", ".join(allowed_extensions)}'
        }, status=400)
    
    max_size = 10 * 1024 * 1024
    if audio_file.size > max_size:
        return JsonResponse({
            'success': False,
            'error': f'Файл слишком большой. Максимум 10 МБ'
        }, status=400)
    
    import uuid
    unique_name = f"speaking_{uuid.uuid4().hex[:12]}.{file_ext}"
    
    upload_dir = os.path.join('students', 'speaking', str(request.user.id))
    full_path = os.path.join(upload_dir, unique_name)
    
    saved_path = default_storage.save(full_path, ContentFile(audio_file.read()))
    
    return JsonResponse({
        'success': True,
        'file_path': saved_path,
        'audio_url': default_storage.url(saved_path),
    })


@login_required
def test_start(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='test')
    test = item.test
    
    if not test:
        messages.error(request, 'Тест не найден!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    try:
        if review_services.requires_manual_review(item):
            last_sub = review_services.latest_submission(enrollment, item)
            if last_sub:
                if last_sub.is_pending:
                    messages.warning(request, 'Этот тест уже отправлен на проверку. Дождитесь ответа преподавателя.')
                    return redirect('students:course_learn', pk=item.module.course.pk)
                if last_sub.is_approved:
                    messages.info(request, 'Этот тест уже зачтён!')
                    return redirect('students:course_learn', pk=item.module.course.pk)
                if last_sub.is_rejected and not last_sub.retry_allowed:
                    messages.warning(request, 'Тест не зачтён. Преподаватель пока не разрешил повторную попытку.')
                    return redirect('students:course_learn', pk=item.module.course.pk)
    except Exception as e:
        print(f"⚠️ review_services error: {e}")
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие элементы!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    if test.max_attempts > 0:
        attempts_count = TestAttempt.objects.filter(
            student=request.user,
            test=test,
            completed_at__isnull=False
        ).count()
        if attempts_count >= test.max_attempts:
            messages.error(request, f'Вы исчерпали все попытки ({test.max_attempts})!')
            return redirect('students:course_learn', pk=item.module.course.pk)
    
    progress, created = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    if created or not progress.started_at:
        progress.started_at = timezone.now()
        progress.save(update_fields=['started_at'])
    
    return redirect('students:test_take', pk=item.pk)


@login_required
def test_take(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='test')
    test = item.test

    if not test:
        messages.error(request, 'Тест не найден!')
        return redirect('students:dashboard')

    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )

    existing_attempt = TestAttempt.objects.filter(
        student=request.user,
        test=test,
        enrollment=enrollment,
        completed_at__isnull=True
    ).first()

    if existing_attempt:
        attempt = existing_attempt
        # FIX: started_at больше НЕ сбрасываем на F5 — таймер идёт непрерывно
        # от первого открытия. Если время уже истекло — принудительно завершаем
        # попытку (а не выдаём свежие минуты).
        if test.time_limit and test.time_limit > 0 and attempt.started_at:
            elapsed = (timezone.now() - attempt.started_at).total_seconds()
            if elapsed >= test.time_limit * 60:
                attempt.completed_at = timezone.now()
                attempt.time_spent = int(test.time_limit * 60)
                attempt.save(update_fields=['completed_at', 'time_spent'])
                attempt.calculate_results()
                messages.warning(request, 'Время на тест истекло. Результаты сохранены.')
                return redirect('students:test_results', attempt_pk=attempt.pk)
    else:
        # SECURITY FIX: test_take доступен по прямому URL, поэтому перед созданием
        # новой попытки дублируем ВСЕ проверки из test_start — иначе лимит попыток,
        # блокировку элементов и статус ручной проверки можно обойти.
        try:
            if review_services.requires_manual_review(item):
                last_sub = review_services.latest_submission(enrollment, item)
                if last_sub:
                    if last_sub.is_pending:
                        messages.warning(request, 'Этот тест уже отправлен на проверку. Дождитесь ответа преподавателя.')
                        return redirect('students:course_learn', pk=item.module.course.pk)
                    if last_sub.is_approved:
                        messages.info(request, 'Этот тест уже зачтён!')
                        return redirect('students:course_learn', pk=item.module.course.pk)
                    if last_sub.is_rejected and not last_sub.retry_allowed:
                        messages.warning(request, 'Тест не зачтён. Преподаватель пока не разрешил повторную попытку.')
                        return redirect('students:course_learn', pk=item.module.course.pk)
        except Exception as e:
            print(f"⚠️ review_services error: {e}")

        if not enrollment.can_access_item(item):
            messages.warning(request, 'Сначала завершите предыдущие элементы!')
            return redirect('students:course_learn', pk=item.module.course.pk)

        if test.max_attempts > 0:
            attempts_count = TestAttempt.objects.filter(
                student=request.user,
                test=test,
                completed_at__isnull=False
            ).count()
            if attempts_count >= test.max_attempts:
                messages.error(request, f'Вы исчерпали все попытки ({test.max_attempts})!')
                return redirect('students:course_learn', pk=item.module.course.pk)

        attempt = TestAttempt.objects.create(
            student=request.user,
            test=test,
            enrollment=enrollment,
            max_score=test.get_total_points(),
            started_at=timezone.now()
        )

    questions = test.questions.prefetch_related('answers').order_by('order')

    if test.shuffle_questions:
        questions = list(questions)
        random.shuffle(questions)

    # Сколько секунд осталось — считается на сервере, чтобы F5 не сбрасывал таймер
    time_left = None
    if test.time_limit and test.time_limit > 0 and attempt.started_at:
        elapsed = (timezone.now() - attempt.started_at).total_seconds()
        time_left = max(0, int(test.time_limit * 60 - elapsed))

    context = {
        'item': item,
        'test': test,
        'attempt': attempt,
        'questions': questions,
        'enrollment': enrollment,
        'time_left': time_left,
    }
    return render(request, 'students/test_take.html', context)


@login_required
@require_POST
def test_submit(request, attempt_pk):
    attempt = get_object_or_404(
        TestAttempt,
        pk=attempt_pk,
        student=request.user,
        completed_at__isnull=True
    )
    
    if attempt.started_at:
        time_spent = (timezone.now() - attempt.started_at).total_seconds()
        cap = attempt.test.time_limit * 60 if attempt.test.time_limit else 3 * 3600
        attempt.time_spent = int(min(time_spent, cap))
    
    attempt.answers.all().delete()
    
    for question in attempt.test.questions.all():
        field_name = f'question_{question.pk}'
        
        if question.question_type == 'text':
            text_answer = request.POST.get(field_name, '')
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=[],
                text_answer=text_answer,
                is_correct=False
            )
        elif question.question_type == 'multiple':
            selected = request.POST.getlist(field_name)
            selected_ids = [int(s) for s in selected if s.isdigit()]
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=selected_ids,
                text_answer='',
                is_correct=False
            )
        elif question.question_type == 'true_false':
            selected = request.POST.get(field_name, '')
            if selected == 'true':
                answer_text = 'Верно'
            elif selected == 'false':
                answer_text = 'Неверно'
            else:
                answer_text = ''
            
            selected_answer = question.answers.filter(answer_text=answer_text).first() if answer_text else None
            selected_ids = [selected_answer.pk] if selected_answer else []
            
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=selected_ids,
                text_answer=selected,
                is_correct=False
            )
        elif question.question_type == 'fill_blank':
            blanks_answers = {}
            for key, value in request.POST.items():
                if key.startswith(f'{field_name}_blank_'):
                    blank_index = int(key.split('_')[-1])
                    blanks_answers[blank_index] = value
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=[],
                text_answer=json.dumps(blanks_answers),
                is_correct=False
            )
        elif question.question_type == 'matching':
            matches_json = request.POST.get(f'{field_name}_matches', '{}')
            try:
                matches = json.loads(matches_json)
            except:
                matches = {}
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=[],
                text_answer=json.dumps(matches),
                is_correct=False
            )
        elif question.question_type == 'ordering':
            order_json = request.POST.get(f'{field_name}_order', '[]')
            try:
                order_data = json.loads(order_json)
            except:
                order_data = []
            
            config = question.config
            items = config.get('items', [])
            correct_order = [item['text'] for item in items]
            is_correct = (order_data == correct_order)
            
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=[],
                text_answer=json.dumps(order_data),
                is_correct=is_correct
            )
        else:
            selected = request.POST.get(field_name, '')
            selected_ids = [int(selected)] if selected.isdigit() else []
            submission = TestAnswerSubmission.objects.create(
                attempt=attempt,
                question=question,
                selected_answers=selected_ids,
                text_answer='',
                is_correct=False
            )
        
        submission.check_answer()
    
    attempt.calculate_results()
    attempt.completed_at = timezone.now()
    attempt.save(update_fields=['score', 'max_score', 'percentage', 'is_passed', 'completed_at', 'time_spent'])
    
    if attempt.enrollment:
        item = ModuleItem.objects.filter(
            test=attempt.test,
            module__course=attempt.enrollment.course
        ).first()
        
        if item:
            try:
                if review_services.requires_manual_review(item):
                    review_services.submit_for_review(
                        enrollment=attempt.enrollment,
                        module_item=item,
                        student=request.user,
                        auto_score=attempt.percentage,
                        test_attempt=attempt,
                    )
                    return redirect('students:test_results', attempt_pk=attempt.pk)
            except Exception as e:
                print(f"⚠️ review_services error: {e}")

            progress, _ = ItemProgress.objects.get_or_create(
                enrollment=attempt.enrollment,
                module_item=item,
            )
            progress.mark_completed(score=attempt.percentage)
    
    return redirect('students:test_results', attempt_pk=attempt.pk)


@login_required
def test_results(request, attempt_pk):
    attempt = get_object_or_404(
        TestAttempt,
        pk=attempt_pk,
        student=request.user
    )
    
    submissions = attempt.answers.select_related('question').prefetch_related(
        'question__answers'
    ).order_by('question__order')
    
    answers_data = []
    for submission in submissions:
        question = submission.question
        
        correct_answers = []
        for answer in question.answers.all():
            if answer.is_correct:
                correct_answers.append(answer.answer_text)
        
        user_answer_display = ""
        
        if question.question_type == 'single':
            selected_answer = question.answers.filter(pk__in=submission.selected_answers).first()
            user_answer_display = selected_answer.answer_text if selected_answer else "(не выбран)"
        elif question.question_type == 'multiple':
            selected_answers = question.answers.filter(pk__in=submission.selected_answers)
            user_answer_display = ", ".join([a.answer_text for a in selected_answers]) if selected_answers else "(не выбран)"
        elif question.question_type == 'text':
            user_answer_display = submission.text_answer if submission.text_answer else "(не указан)"
        elif question.question_type == 'true_false':
            if submission.selected_answers:
                selected_answer = question.answers.filter(pk__in=submission.selected_answers).first()
                user_answer_display = selected_answer.answer_text if selected_answer else "(не выбран)"
            else:
                user_answer_display = "(не выбран)"
        elif question.question_type == 'fill_blank':
            try:
                blanks = json.loads(submission.text_answer) if submission.text_answer else {}
                user_answer_display = ", ".join([f"Пропуск {int(k)+1}: {v}" for k, v in blanks.items()])
            except:
                user_answer_display = submission.text_answer or "(не указан)"
        elif question.question_type == 'matching':
            try:
                matches = json.loads(submission.text_answer) if submission.text_answer else {}
                user_answer_display = ", ".join([f"{k} → {v}" for k, v in matches.items()])
            except:
                user_answer_display = submission.text_answer or "(не указано)"
        elif question.question_type == 'ordering':
            try:
                order_data = json.loads(submission.text_answer) if submission.text_answer else {}
                if order_data:
                    items = list(order_data.items())
                    items.sort(key=lambda x: int(x[1]) if str(x[1]).isdigit() else 0)
                    user_answer_display = " → ".join([item[0] for item in items])
                else:
                    user_answer_display = "(не указан)"
            except:
                user_answer_display = submission.text_answer or "(не указан)"
        
        correct_answer_display = ", ".join(correct_answers) if correct_answers else "Нет правильного ответа"
        
        answers_data.append({
            'question': question,
            'is_correct': submission.is_correct,
            'points_earned': question.points if submission.is_correct else 0,
            'points_max': question.points,
            'user_answer': user_answer_display,
            'correct_answer': correct_answer_display,
            'question_type': question.question_type,
        })
    
    # SECURITY FIX: не показываем правильные ответы, пока у студента
    # остались попытки — иначе вторая попытка сдаётся идеально по шпаргалке.
    completed_attempts = TestAttempt.objects.filter(
        student=request.user,
        test=attempt.test,
        completed_at__isnull=False
    ).count()
    no_attempts_left = (
        attempt.test.max_attempts > 0
        and completed_attempts >= attempt.test.max_attempts
    )
    show_correct = attempt.is_passed or no_attempts_left

    context = {
        'attempt': attempt,
        'answers': answers_data,
        'show_correct': show_correct,
    }
    return render(request, 'students/test_results.html', context)


@login_required
def video_watch(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='video')
    video = item.video
    
    if not video:
        messages.error(request, 'Видео не найдено!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие элементы!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    progress, created = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    if created or not progress.started_at:
        progress.started_at = timezone.now()
        progress.save(update_fields=['started_at'])
    
    video_progress, _ = VideoProgress.objects.get_or_create(
        student=request.user,
        video=video,
        enrollment=enrollment
    )
    
    from . import views_sessions
    next_item = views_sessions.get_next_item_after(request, enrollment, item)

    # Интерактивные субтитры (караоке) для языковых видео
    karaoke_transcript = None
    if getattr(video, 'has_karaoke_subtitles', None) and video.has_karaoke_subtitles():
        import json as _json
        karaoke_transcript = _json.dumps(video.transcript, ensure_ascii=False)

    context = {
        'item': item,
        'video': video,
        'enrollment': enrollment,
        'progress': progress,
        'video_progress': video_progress,
        'next_item': next_item,
        'karaoke_transcript': karaoke_transcript,
    }
    return render(request, 'students/video_watch.html', context)


@login_required
@require_POST
def video_progress_update(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='video')
    video = item.video
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        data = {}
    
    # BUGFIX: шаблон video_watch.html отправляет ключи current_position/total_duration,
    # а view читала current_time/duration — всегда приходили нули, update_progress(0, 0)
    # никогда не завершал видео. Принимаем оба варианта ключей.
    current_time = data.get('current_position', data.get('current_time', 0))
    duration = data.get('total_duration', data.get('duration', 0))

    if not isinstance(current_time, (int, float)) or not isinstance(duration, (int, float)):
        return JsonResponse({'success': False, 'error': 'Некорректные данные'}, status=400)

    video_progress, _ = VideoProgress.objects.get_or_create(
        student=request.user,
        video=video,
        enrollment=enrollment
    )

    video_progress.update_progress(current_time, duration)

    next_item_url = None
    next_item_id = None
    is_course_completed = False

    # SECURITY FIX: флаг force_complete от клиента больше не принимается —
    # он позволял засчитать видео без просмотра одним fetch-запросом.
    # Завершение определяется только серверной логикой VideoProgress.
    if video_progress.is_completed:
        item_progress, _ = ItemProgress.objects.get_or_create(
            enrollment=enrollment,
            module_item=item
        )
        if not item_progress.is_completed:
            item_progress.mark_completed(score=100)
            
            from . import views_sessions
            next_item = views_sessions.get_next_item_after(request, enrollment, item)
            if next_item:
                next_item_url = reverse('students:item_start', args=[next_item.pk])
                next_item_id = next_item.pk
            elif request.session.get(views_sessions.SESSION_KEY):
                # Последний шаг активной сессии: возвращаемся на course_learn,
                # который перенаправит на экран поздравления
                next_item_url = reverse('students:course_learn', args=[item.module.course.pk])
            else:
                is_course_completed = True
    
    return JsonResponse({
        'success': True,
        'is_completed': video_progress.is_completed,
        'next_url': next_item_url,
        'next_item_id': next_item_id,
        'is_course_completed': is_course_completed
    })


@login_required
def material_view(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='material')
    material = item.teacher_material
    
    if not material:
        messages.error(request, 'Материал не найден!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие элементы!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    context = {
        'item': item,
        'material': material,
        'enrollment': enrollment,
    }
    return render(request, 'students/material_download_view.html', context)


@login_required
def profile(request):
    profile = get_or_create_student_profile(request.user)

    earned_achievements = StudentAchievement.objects.filter(
        student=request.user
    ).select_related('achievement').order_by('-earned_at')

    all_achievements = Achievement.objects.filter(is_active=True)
    earned_ids = [ea.achievement_id for ea in earned_achievements]

    if request.method == 'POST':
        user = request.user
        errors = []

        # SECURITY FIX: username/email/аватар валидируются, вместо записи «как есть»
        # (раньше занятый username давал IntegrityError → 500, email не проверялся,
        # а аватаром можно было залить файл любого типа и размера).
        new_username = request.POST.get('username', user.username).strip()
        new_email = request.POST.get('email', user.email).strip()

        if new_username != user.username:
            if not re.match(r'^[\w.@+-]{3,150}$', new_username):
                errors.append('Недопустимое имя пользователя (3-150 символов: буквы, цифры, @/./+/-/_).')
            elif CustomUser.objects.filter(username__iexact=new_username).exclude(pk=user.pk).exists():
                errors.append('Это имя пользователя уже занято.')

        if new_email != user.email:
            try:
                validate_email(new_email)
            except ValidationError:
                errors.append('Некорректный адрес электронной почты.')
            else:
                if CustomUser.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                    errors.append('Этот email уже используется другим аккаунтом.')

        avatar_file = request.FILES.get('avatar')
        if avatar_file:
            allowed_avatar_ext = ('jpg', 'jpeg', 'png', 'gif', 'webp')
            avatar_ext = avatar_file.name.rsplit('.', 1)[-1].lower() if '.' in avatar_file.name else ''
            if avatar_ext not in allowed_avatar_ext:
                errors.append('Аватар: допускаются только изображения (jpg, png, gif, webp).')
            elif avatar_file.size > 5 * 1024 * 1024:
                errors.append('Аватар: файл слишком большой (максимум 5 МБ).')

        if errors:
            for error in errors:
                messages.error(request, error)
            return redirect('students:profile')

        user.first_name = request.POST.get('first_name', '')[:150]
        user.last_name = request.POST.get('last_name', '')[:150]
        user.username = new_username
        user.email = new_email
        user.occupation = request.POST.get('occupation', '')
        user.learning_languages = request.POST.get('learning_languages', '')
        profile.bio = request.POST.get('bio', '')

        if avatar_file:
            if user.avatar:
                user.avatar.delete()
            user.avatar = avatar_file

        user.save()
        profile.save()

        check_all_achievements(request.user)

        messages.success(request, 'Профиль успешно обновлен!')
        return redirect('students:profile')

    context = {
        'profile': profile,
        'earned_achievements': earned_achievements,
        'all_achievements': all_achievements,
        'earned_ids': earned_ids,
        'user': request.user,
        'occupation_choices': CustomUser.OCCUPATION_CHOICES,
        'language_choices': CustomUser.LEARNING_LANGUAGE_CHOICES,
    }
    return render(request, 'students/profile.html', context)


@login_required
def profile_detail(request, user_id):
    target_user = get_object_or_404(CustomUser, id=user_id, is_active=True)
    
    if target_user == request.user:
        return redirect('students:profile')
    
    profile, created = StudentProfile.objects.get_or_create(user=target_user)
    
    achievements_count = StudentAchievement.objects.filter(student=target_user).count()
    courses_completed = CourseEnrollment.objects.filter(
        student=target_user,
        status='completed'
    ).count()
    
    profile_stats = {
        'level': profile.get_level(),
        'xp_points': profile.xp_points,
        'current_level_xp': profile.get_current_level_xp(),
        'xp_for_next_level': profile.get_xp_for_next_level(),
        'streak_days': profile.streak_days,
        'achievements_count': achievements_count,
        'courses_completed': courses_completed,
        'achievements_total': Achievement.objects.filter(is_active=True).count(),
        'rank': StudentProfile.objects.filter(xp_points__gt=profile.xp_points).count() + 1,
    }
    
    earned_achievements = StudentAchievement.objects.filter(
        student=target_user
    ).select_related('achievement').order_by('-earned_at')
    
    level_progress = 0
    if profile_stats['xp_for_next_level'] > 0:
        level_progress = int((profile_stats['current_level_xp'] / profile_stats['xp_for_next_level']) * 100)
    
    context = {
        'target_user': target_user,
        'profile': profile,
        'profile_stats': profile_stats,
        'earned_achievements': earned_achievements,
        'level_progress': level_progress,
    }
    return render(request, 'students/profile_detail.html', context)


@login_required
def achievements(request):
    check_all_achievements(request.user)
    
    new_achievements = StudentAchievement.objects.filter(
        student=request.user,
        is_seen=False
    ).select_related('achievement')
    
    new_achievements_data = []
    for sa in new_achievements:
        new_achievements_data.append({
            'id': sa.id,
            'name': sa.achievement.name,
            'description': sa.achievement.description,
            'icon_emoji': sa.achievement.icon_emoji,
            'icon_url': sa.achievement.icon.url if sa.achievement.icon else None,
            'rarity': sa.achievement.get_rarity_display(),
            'rarity_color': sa.achievement.get_rarity_color(),
            'xp_reward': sa.achievement.xp_reward,
            'earned_at': sa.earned_at.strftime('%d.%m.%Y %H:%M'),
        })
    
    new_achievements.update(is_seen=True)
    
    all_achievements = Achievement.objects.filter(is_active=True).order_by('order', 'name')
    
    earned_achievements = StudentAchievement.objects.filter(
        student=request.user
    ).select_related('achievement')
    
    earned_dict = {ea.achievement_id: ea for ea in earned_achievements}
    earned_ids = list(earned_dict.keys())
    
    achievements_data = []
    for achievement in all_achievements:
        earned = earned_dict.get(achievement.id)
        achievements_data.append({
            'id': achievement.id,
            'name': achievement.name,
            'description': achievement.description,
            'condition_display': achievement.get_condition_display_text(),
            'icon_emoji': achievement.icon_emoji,
            'icon_url': achievement.icon.url if achievement.icon else None,
            'rarity': achievement.rarity,
            'rarity_display': achievement.get_rarity_display(),
            'rarity_color': achievement.get_rarity_color(),
            'xp_reward': achievement.xp_reward,
            'is_earned': earned is not None,
            'earned_at': earned.earned_at.strftime('%d.%m.%Y в %H:%M') if earned else None,
        })
    
    context = {
        'achievements': achievements_data,
        'earned_count': len(earned_ids),
        'total_count': all_achievements.count(),
        'new_achievements': new_achievements_data,
    }
    return render(request, 'students/achievements.html', context)


@login_required
@require_POST
def mark_achievement_seen(request):
    try:
        data = json.loads(request.body)
        achievement_id = data.get('achievement_id')
        
        if achievement_id:
            StudentAchievement.objects.filter(
                student=request.user,
                id=achievement_id
            ).update(is_seen=True)
        
        return JsonResponse({'success': True})
    except Exception as e:
        # SECURITY FIX: детали внутренней ошибки — в лог, клиенту общее сообщение
        print(f"mark_achievement_seen error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


def _weekly_xp_case():
    """SQL-выражение: XP за элемент по его типу (значения из XP_BY_ITEM_TYPE)."""
    from django.db.models import Case, When, Value, IntegerField
    from teachers.models import ModuleItem
    return Case(
        *[
            When(item_progress__module_item__item_type=item_type, then=Value(xp))
            for item_type, xp in ModuleItem.XP_BY_ITEM_TYPE.items()
        ],
        default=Value(10),
        output_field=IntegerField(),
    )


@login_required
def leaderboard(request):
    period = request.GET.get('period', 'all')
    if period not in ('all', 'week'):
        period = 'all'

    user_profile = get_or_create_student_profile(request.user)

    def _assign_ranks(entries):
        """entries: список (profile, xp). Присваивает profile.rank с учётом равных XP.

        Dense rank: одинаковый XP → одинаковый номер. Например:
        XP: 100, 50, 50, 20, 0, 0, 0 → ранги: 1, 2, 2, 4, 5, 5, 5.
        Сортировка при равенстве — по username (стабильно и предсказуемо).
        Возвращает список Profile (не кортежей!), у каждого уже есть .rank и .period_xp.
        """
        ordered_pairs = sorted(
            entries,
            key=lambda pair: (-pair[1], (pair[0].user.username or '').lower()),
        )
        prev_xp = None
        prev_rank = 0
        ordered_profiles = []
        for i, (profile, xp) in enumerate(ordered_pairs, start=1):
            if xp != prev_xp:
                prev_rank = i
                prev_xp = xp
            profile.period_xp = xp
            profile.rank = prev_rank
            ordered_profiles.append(profile)
        return ordered_profiles

    if period == 'week':
        # Недельный XP: сумма баллов за элементы, ВПЕРВЫЕ пройденные
        # за последние 7 дней. Журнала начислений нет, поэтому считаем
        # по ItemProgress.completed_at — один агрегирующий SQL-запрос,
        # без Python-циклов по всем пользователям.
        week_ago = timezone.now() - timedelta(days=7)
        weekly_filter = Q(
            item_progress__is_completed=True,
            item_progress__completed_at__gte=week_ago,
        )
        enroll_qs = CourseEnrollment.objects.filter(weekly_filter).values(
            'student_id'
        ).annotate(weekly_xp=Sum(_weekly_xp_case(), filter=weekly_filter))
        weekly_by_student = {row['student_id']: row['weekly_xp'] or 0 for row in enroll_qs}

        # Только те, у кого есть хоть какой-то XP за неделю, попадают в список.
        # Это ожидаемое поведение: "рейтинг недели" не должен быть из одних нулей.
        profiles_raw = list(
            StudentProfile.objects.select_related('user').filter(
                user_id__in=[uid for uid, xp in weekly_by_student.items() if xp > 0]
            )
        )
        entries = [(p, weekly_by_student.get(p.user_id, 0)) for p in profiles_raw]
        ranked = _assign_ranks(entries)

        my_xp = weekly_by_student.get(request.user.id, 0)
        user_profile.period_xp = my_xp
    else:
        profiles_raw = list(
            StudentProfile.objects.select_related('user')
        )
        entries = [(p, p.xp_points or 0) for p in profiles_raw]
        ranked = _assign_ranks(entries)

        user_profile.period_xp = user_profile.xp_points or 0

    paginator = Paginator(ranked, 50)
    profiles = paginator.get_page(request.GET.get('page'))
    top_three = ranked[:3]

    # Ранг текущего пользователя: берём из уже посчитанного dense rank.
    # Если пользователя нет в ranked (например, week и он не набрал XP) —
    # показываем прочерк, а не выдуманное «1».
    user_rank = None
    for p in ranked:
        if p.user_id == request.user.id:
            user_rank = p.rank
            break

    context = {
        'profiles': profiles,
        'user_profile': user_profile,
        'user_rank': user_rank,
        'total_count': paginator.count,
        'top_three': top_three,
        'period': period,
    }
    return render(request, 'students/leaderboard.html', context)


@login_required
@require_POST
def delete_avatar(request):
    try:
        if request.user.avatar:
            request.user.avatar.delete()
            request.user.avatar = None
            request.user.save()
            return JsonResponse({'success': True})
        return JsonResponse({'success': False, 'error': 'Аватар не найден'})
    except Exception as e:
        print(f"delete_avatar error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


@login_required
@require_POST
def mark_notification_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    notification.is_read = True
    notification.save()
    return JsonResponse({'success': True})


@login_required
@require_POST
def mark_all_notifications_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'success': True})


@login_required
def notifications(request):
    notifications = Notification.objects.filter(
        user=request.user
    ).order_by('-created_at')[:8]
    
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    
    context = {
        'notifications': notifications,
    }
    return render(request, 'students/notifications.html', context)


@login_required
@require_GET
def load_more_notifications(request):
    page = int(request.GET.get('page', 1))
    per_page = 8
    
    notifications = Notification.objects.filter(
        user=request.user
    ).order_by('-created_at')
    
    paginator = Paginator(notifications, per_page)
    
    if page > paginator.num_pages:
        return JsonResponse({
            'notifications': [],
            'has_next': False
        })
    
    page_obj = paginator.page(page)
    
    notifications_data = []
    for notification in page_obj:
        if notification.notification_type == 'success':
            icon_bg = '#eaf8e6'
            icon_svg = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#3a8c00" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>'
        elif notification.notification_type == 'achievement':
            icon_bg = '#fffbe6'
            icon_svg = '<svg width="24" height="24" viewBox="0 0 24 24" fill="#ffc800"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/></svg>'
        else:
            icon_bg = '#e6f4fd'
            icon_svg = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#1c7dbf" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>'
        
        time_ago = timesince(notification.created_at)
        
        notifications_data.append({
            'id': notification.pk,
            'title': notification.title,
            'message': notification.message,
            'is_read': notification.is_read,
            'link': notification.link,
            'time_ago': f"{time_ago} назад",
            'icon_bg': icon_bg,
            'icon_svg': icon_svg,
        })
    
    return JsonResponse({
        'notifications': notifications_data,
        'has_next': page < paginator.num_pages
    })


@login_required
@require_POST
def delete_notification(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    notification.delete()
    return JsonResponse({'success': True})


@login_required
@require_POST
def delete_all_notifications(request):
    try:
        count = Notification.objects.filter(user=request.user).count()
        Notification.objects.filter(user=request.user).delete()
        return JsonResponse({
            'success': True, 
            'deleted_count': count,
            'message': f'Удалено {count} уведомлений'
        })
    except Exception as e:
        print(f"delete_all_notifications error: {e}")
        return JsonResponse({
            'success': False,
            'error': 'Произошла ошибка'
        }, status=500)


def log_security_violation(user, violation_type, test=None, attempt=None, request=None):
    try:
        violation, created = SecurityViolation.objects.get_or_create(
            user=user,
            test=test,
            attempt=attempt,
            violation_type=violation_type,
            defaults={
                'violation_count': 1,
                'user_agent': request.META.get('HTTP_USER_AGENT', '') if request else '',
                'ip_address': get_client_ip(request) if request else None
            }
        )
        if not created:
            violation.increment_count()
        return violation
    except Exception as e:
        print(f"Error logging security violation: {e}")
        return None


def get_client_ip(request):
    # SECURITY FIX: заголовок X-Forwarded-For клиент может подделать,
    # поэтому по умолчанию берём REMOTE_ADDR. Если приложение стоит за
    # доверенным прокси (nginx), настройте прокси перезаписывать заголовок
    # и используйте django-ipware или доверенный список прокси.
    return request.META.get('REMOTE_ADDR')


@login_required
@require_POST
def screenshot_attempt(request):
    try:
        data = json.loads(request.body)
        test_id = data.get('test_id')
        attempt_id = data.get('attempt_id')
        
        test = None
        attempt = None
        if test_id:
            test = get_object_or_404(Test, pk=test_id)
        if attempt_id:
            # SECURITY FIX: попытка должна принадлежать текущему студенту,
            # иначе можно логировать «нарушения» на чужие попытки.
            attempt = get_object_or_404(TestAttempt, pk=attempt_id, student=request.user)
        
        log_security_violation(
            user=request.user,
            violation_type='screenshot',
            test=test,
            attempt=attempt,
            request=request
        )
        
        return JsonResponse({'success': True})
    except Exception as e:
        print(f"security violation log error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


@login_required
@require_POST
def tab_switch_attempt(request):
    try:
        data = json.loads(request.body)
        test_id = data.get('test_id')
        attempt_id = data.get('attempt_id')
        
        test = None
        attempt = None
        if test_id:
            test = get_object_or_404(Test, pk=test_id)
        if attempt_id:
            # SECURITY FIX: попытка должна принадлежать текущему студенту,
            # иначе можно логировать «нарушения» на чужие попытки.
            attempt = get_object_or_404(TestAttempt, pk=attempt_id, student=request.user)
        
        log_security_violation(
            user=request.user,
            violation_type='tab_switch',
            test=test,
            attempt=attempt,
            request=request
        )
        
        return JsonResponse({'success': True})
    except Exception as e:
        print(f"security violation log error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


@login_required
@require_POST
def copy_attempt(request):
    try:
        data = json.loads(request.body)
        test_id = data.get('test_id')
        attempt_id = data.get('attempt_id')
        
        test = None
        attempt = None
        if test_id:
            test = get_object_or_404(Test, pk=test_id)
        if attempt_id:
            # SECURITY FIX: попытка должна принадлежать текущему студенту,
            # иначе можно логировать «нарушения» на чужие попытки.
            attempt = get_object_or_404(TestAttempt, pk=attempt_id, student=request.user)
        
        log_security_violation(
            user=request.user,
            violation_type='copy',
            test=test,
            attempt=attempt,
            request=request
        )
        
        return JsonResponse({'success': True})
    except Exception as e:
        print(f"security violation log error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


@login_required
@require_POST
def security_report(request):
    """Универсальный эндпоинт логирования нарушений безопасности на тестах.
    Принимает JSON: {violation_type, test_id, attempt_id}."""
    ALLOWED_VIOLATION_TYPES = {
        'screenshot', 'tab_switch', 'copy', 'paste', 'devtools',
        'fullscreen_exit', 'right_click', 'print', 'blur',
    }
    try:
        data = json.loads(request.body)
        violation_type = str(data.get('violation_type', '')).strip()
        if violation_type not in ALLOWED_VIOLATION_TYPES:
            return JsonResponse({'success': False, 'error': 'Неизвестный тип нарушения'}, status=400)

        test_id = data.get('test_id')
        attempt_id = data.get('attempt_id')

        test = None
        attempt = None
        if test_id:
            test = get_object_or_404(Test, pk=test_id)
        if attempt_id:
            # SECURITY: попытка должна принадлежать текущему студенту,
            # иначе можно логировать «нарушения» на чужие попытки.
            attempt = get_object_or_404(TestAttempt, pk=attempt_id, student=request.user)

        log_security_violation(
            user=request.user,
            violation_type=violation_type,
            test=test,
            attempt=attempt,
            request=request
        )

        return JsonResponse({'success': True})
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Некорректный JSON'}, status=400)
    except Exception as e:
        print(f"security violation log error: {e}")
        return JsonResponse({'success': False, 'error': 'Произошла ошибка'}, status=500)


# SECURITY FIX: три вьюхи ниже были единственными без @login_required —
# любой аноним мог просматривать и скачивать все материалы.
@login_required
def materials_list(request):
    categories = MaterialCategory.objects.all().order_by('order')
    for category in categories:
        category.materials_count = TeacherMaterial.objects.filter(
            category=category,
            is_published=True
        ).count()
    context = {'categories': categories}
    return render(request, 'students/materials_list.html', context)


@login_required
def material_category_detail(request, slug):
    category = get_object_or_404(MaterialCategory, slug=slug)
    materials = TeacherMaterial.objects.filter(
        category=category,
        is_published=True
    ).order_by('-created_at')
    paginator = Paginator(materials, 12)
    page = request.GET.get('page')
    materials = paginator.get_page(page)
    context = {
        'category': category,
        'materials': materials,
    }
    return render(request, 'students/material_category_detail.html', context)


@login_required
def material_download(request, pk):
    material = get_object_or_404(TeacherMaterial, pk=pk, is_published=True)
    material.downloads_count += 1
    material.save(update_fields=['downloads_count'])
    if material.file:
        response = FileResponse(material.file.open('rb'), as_attachment=True, filename=material.file.name.split('/')[-1])
        return response
    messages.error(request, 'Файл не найден')
    return redirect('students:materials')


@login_required
def material_download_and_complete(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, item_type='material')
    material = item.teacher_material
    
    if not material:
        messages.error(request, 'Материал не найден!')
        return redirect('students:dashboard')
    
    enrollment = get_object_or_404(
        CourseEnrollment,
        student=request.user,
        course=item.module.course
    )
    
    if not enrollment.can_access_item(item):
        messages.warning(request, 'Сначала завершите предыдущие элементы!')
        return redirect('students:course_learn', pk=item.module.course.pk)
    
    material.downloads_count += 1
    material.save(update_fields=['downloads_count'])
    
    progress, _ = ItemProgress.objects.get_or_create(
        enrollment=enrollment,
        module_item=item
    )
    
    if not progress.is_completed:
        progress.mark_completed(score=100)
        messages.success(request, 'Материал изучен! Задание выполнено.')
    
    if material.file:
        response = FileResponse(material.file.open('rb'), as_attachment=True, filename=material.file.name.split('/')[-1])
        response['Refresh'] = '2; url=' + reverse('students:course_learn', args=[item.module.course.pk])
        return response
    
    messages.error(request, 'Файл не найден')
    return redirect('students:course_learn', pk=item.module.course.pk)