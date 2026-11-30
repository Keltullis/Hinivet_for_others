import json
import logging
import os
import random
import subprocess
import threading
import uuid
from datetime import timedelta, datetime
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Avg, Sum, Q, Max, Prefetch
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_GET

from django.conf import settings

from .forms import (
    CourseForm, ModuleForm, LessonForm, TestForm, VideoForm, MaterialForm,
    TeacherMaterialForm
)
from .models import (
    Course, Module, ModuleItem, Lesson, Exercise, ExerciseItem,
    Test, TestQuestion, TestAnswer, Video, Material,
    WeeklyActivity, MaterialCategory, TeacherMaterial
)
from .services import trash
from students.models import (
    CourseEnrollment, ItemProgress, ExerciseAttempt, TestAttempt,
    Notification,  # ЕДИНАЯ модель уведомлений для всех ролей
)
from vocabulary.services import get_or_create_word
from private_courses import services as review_services

from live_lessons.models import LiveLesson

logger = logging.getLogger(__name__)


def compress_video_with_ffmpeg(video_instance):
    try:
        original_path = video_instance.video_file.path
        if not os.path.exists(original_path):
            video_instance.processing_error = "Файл не найден"
            video_instance.save(update_fields=['processing_error'])
            return False
        original_size = os.path.getsize(original_path)
        video_instance.file_size = original_size
        try:
            cmd_probe = [
                'ffprobe', '-v', 'error', '-show_entries',
                'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1',
                original_path
            ]
            result = subprocess.run(cmd_probe, capture_output=True, text=True, timeout=30)
            if result.returncode == 0 and result.stdout:
                duration = float(result.stdout.strip())
                video_instance.duration = int(duration)
                video_instance.save(update_fields=['duration', 'file_size'])
        except Exception as e:
            print(f"Error getting duration: {e}")
        if video_instance.duration > 2400:
            video_instance.processing_error = "Видео длиннее 40 минут. Максимальная длительность: 40 минут"
            video_instance.save(update_fields=['processing_error'])
            return False
        unique_id = uuid.uuid4().hex[:8]
        compressed_filename = f"compressed_{unique_id}.mp4"
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'videos/temp/')
        os.makedirs(temp_dir, exist_ok=True)
        temp_path = os.path.join(temp_dir, compressed_filename)
        cmd = [
            'ffmpeg', '-i', original_path,
            '-vf', 'scale=1280:720',
            '-c:v', 'libx264',
            '-b:v', '1M',
            '-maxrate', '1.5M',
            '-bufsize', '2M',
            '-c:a', 'aac',
            '-b:a', '128k',
            '-movflags', '+faststart',
            '-preset', 'medium',
            '-y', temp_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if result.returncode != 0:
            cmd_fallback = [
                'ffmpeg', '-i', original_path,
                '-c:v', 'libx264',
                '-b:v', '1M',
                '-maxrate', '1.5M',
                '-bufsize', '2M',
                '-c:a', 'aac',
                '-b:a', '128k',
                '-movflags', '+faststart',
                '-preset', 'medium',
                '-y', temp_path
            ]
            result = subprocess.run(cmd_fallback, capture_output=True, text=True, timeout=1800)
            if result.returncode != 0:
                video_instance.processing_error = f"Ошибка сжатия: {result.stderr[:500]}"
                video_instance.save(update_fields=['processing_error'])
                return False
        if os.path.exists(temp_path):
            compressed_size = os.path.getsize(temp_path)
            with open(temp_path, 'rb') as f:
                video_instance.compressed_video.save(compressed_filename, f, save=False)
            video_instance.file_size = compressed_size
            os.remove(temp_path)
        video_instance.is_processed = True
        video_instance.processing_error = ""
        video_instance.save(update_fields=['duration', 'file_size', 'compressed_video', 'is_processed', 'processing_error'])
        return True
    except subprocess.TimeoutExpired:
        video_instance.processing_error = "Превышено время обработки видео"
        video_instance.save(update_fields=['processing_error'])
        return False
    except Exception as e:
        video_instance.processing_error = str(e)
        video_instance.save(update_fields=['processing_error'])
        return False


def process_uploaded_video(video_instance):
    ok = compress_video_with_ffmpeg(video_instance)
    if ok and video_instance.lesson_kind == 'language':
        from .services.transcription import transcribe_video
        transcribe_video(video_instance)


def get_sample_data_for_type(exercise_type):
    samples = {
        'flashcards': {
            'cards': [
                {'front': 'Hello', 'back': 'Привет', 'example': 'Hello, world!'},
                {'front': 'Goodbye', 'back': 'До свидания', 'example': 'Goodbye, my friend!'},
                {'front': 'Thank you', 'back': 'Спасибо', 'example': 'Thank you for your help!'}
            ],
            'title': 'Пример флеш-карточек',
            'description': 'Попробуйте переворачивать карточки, нажимая на них'
        },
        'matching': {
            'pairs': [
                {'left': 'Apple', 'right': 'Яблоко'},
                {'left': 'Cat', 'right': 'Кошка'},
                {'left': 'Dog', 'right': 'Собака'},
                {'left': 'Bird', 'right': 'Птица'}
            ],
            'title': 'Пример соединения пар',
            'description': 'Соедините английские слова с их переводом'
        },
        'word_scramble': {
            'words': [
                {'word': 'elephant', 'hint': 'Большое животное с хоботом'},
                {'word': 'giraffe', 'hint': 'Животное с длинной шеей'},
                {'word': 'kangaroo', 'hint': 'Животное, которое прыгает'}
            ],
            'title': 'Пример игры "Составь слово"',
            'description': 'Соберите слово из перемешанных букв'
        },
        'sentence_builder': {
            'sentences': [
                {'text': 'The cat is sleeping on the sofa', 'translation': 'Кошка спит на диване'},
                {'text': 'I like to eat pizza', 'translation': 'Я люблю есть пиццу'}
            ],
            'title': 'Пример "Составь предложение"',
            'description': 'Расположите слова в правильном порядке'
        },
        'fill_blanks': {
            'sentences': [
                {'text': 'I [am] a student', 'answer': 'am'},
                {'text': 'She [is] reading a book', 'answer': 'is'},
                {'text': 'They [are] playing football', 'answer': 'are'}
            ],
            'title': 'Пример "Заполни пропуски"',
            'description': 'Вставьте пропущенные слова'
        },
        'listening': {
            'audio_url': '',
            'transcript': 'This is a sample audio transcript for preview purposes.',
            'questions': [
                {'text': 'What is the main topic of the audio?', 'type': 'single', 'answers': [{'text': 'Topic 1'}, {'text': 'Topic 2'}, {'text': 'Topic 3'}]},
                {'text': 'Is the statement correct?', 'type': 'true_false'}
            ],
            'title': 'Пример аудирования',
            'description': 'Прослушайте аудио и ответьте на вопросы'
        },
        'speaking': {
            'phrases': [
                {'text': 'Hello, how are you?', 'ipa': '/həˈləʊ/', 'translation': 'Привет, как дела?', 'hint': 'Обратите внимание на звук "h"'},
                {'text': 'What is your name?', 'ipa': '/wɒt/', 'translation': 'Как тебя зовут?', 'hint': 'Свяжите слова в вопросе'}
            ],
            'title': 'Пример произношения',
            'description': 'Прослушайте и повторите фразы',
            'pronunciation_tips': 'Старайтесь произносить звуки четко. Обращайте внимание на ударение.'
        }
    }
    return samples.get(exercise_type, {})


def get_student_risk_status(progress_percentage):
    if progress_percentage >= 80:
        return {'status': 'ahead', 'label': 'Опережает', 'color': 'green', 'icon': 'fas fa-rocket'}
    elif progress_percentage >= 50:
        return {'status': 'on_track', 'label': 'В норме', 'color': 'blue', 'icon': 'fas fa-check-circle'}
    elif progress_percentage >= 25:
        return {'status': 'at_risk', 'label': 'Под риском', 'color': 'yellow', 'icon': 'fas fa-exclamation-triangle'}
    else:
        return {'status': 'behind', 'label': 'Отстает', 'color': 'red', 'icon': 'fas fa-hourglass-half'}


def _build_weekly_data(course, weeks=12):
    weekly_data = []
    end_date = timezone.now().date()
    for i in range(weeks):
        week_end = end_date - timedelta(days=7 * i)
        week_start = week_end - timedelta(days=6)
        week_qs = ItemProgress.objects.filter(
            enrollment__course=course,
            is_completed=True,
            completed_at__date__gte=week_start,
            completed_at__date__lte=week_end,
        )
        lessons = week_qs.filter(
            module_item__item_type__in=['lesson', 'video', 'material']
        ).count()
        exercises = week_qs.filter(module_item__item_type='exercise').count()
        tests = week_qs.filter(module_item__item_type='test').count()
        active_students = week_qs.values('enrollment_id').distinct().count()
        weekly_data.insert(0, {
            'week': f"Нед {weeks - i}",
            'week_start': week_start.strftime('%d.%m'),
            'week_end': week_end.strftime('%d.%m'),
            'lessons': lessons,
            'exercises': exercises,
            'tests': tests,
            'total': lessons + exercises + tests,
            'active_students': active_students,
        })
    return weekly_data


def _percent(value):
    """Приводит значение к 0..100 (clamped). Работает и с None, и с '80'."""
    if value is None:
        return 0.0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, min(v, 100.0)), 1)


def _safe_avatar_url(user):
    """URL аватара пользователя или None."""
    if user is None:
        return None
    avatar = getattr(user, 'avatar', None)
    if not avatar:
        return None
    try:
        return avatar.url
    except (ValueError, AttributeError, OSError):
        return None


def _score_to_percent(score, max_points=None):
    """score -> 0..100. С max_points — пропорция, без — уже процент."""
    if score is None:
        return 0.0
    try:
        score_f = float(score)
    except (TypeError, ValueError):
        return 0.0

    if max_points is not None:
        try:
            mp = float(max_points)
        except (TypeError, ValueError):
            mp = 0.0
        if mp > 0:
            return round(max(0.0, min(score_f / mp * 100.0, 100.0)), 1)

    return round(max(0.0, min(score_f, 100.0)), 1)


def _enrollment_avg_score(enrollment):
    """Средний балл студента по курсу."""
    percents = []

    best_ex = {}
    for att in enrollment.exercise_attempts.all():
        p = _percent(att.percentage)
        if att.exercise_id not in best_ex or p > best_ex[att.exercise_id]:
            best_ex[att.exercise_id] = p
    percents.extend(best_ex.values())

    best_t = {}
    for att in TestAttempt.objects.filter(enrollment=enrollment):
        p = _percent(att.percentage)
        if att.test_id not in best_t or p > best_t[att.test_id]:
            best_t[att.test_id] = p
    percents.extend(best_t.values())

    if not percents:
        return 0.0
    return round(sum(percents) / len(percents), 1)


def _course_risk_counts(enrollments):
    risk_counts = {'behind': 0, 'at_risk': 0, 'on_track': 0, 'ahead': 0}
    for enrollment in enrollments:
        risk = get_student_risk_status(enrollment.progress_percent)
        risk_counts[risk['status']] += 1
    return risk_counts


def _enrollments_by_day(teacher, days=30):
    end_date = timezone.now()
    start_date = end_date - timedelta(days=days - 1)
    result = []
    for i in range(days):
        day = (start_date + timedelta(days=i)).date()
        count = CourseEnrollment.objects.filter(
            course__teacher=teacher, enrolled_at__date=day
        ).count()
        result.append({'date': day.strftime('%d.%m'), 'count': count})
    return result


def _course_readiness(course, modules_list):
    modules_count = len(modules_list)
    empty_modules = [m for m in modules_list if len(m.items.all()) == 0]
    total_items = sum(len(m.items.all()) for m in modules_list)

    test_ids = [
        item.test_id
        for m in modules_list
        for item in m.items.all()
        if item.item_type == 'test' and item.test_id
    ]
    tests_without_questions = []
    if test_ids:
        tests_without_questions = list(
            Test.objects.filter(id__in=test_ids)
            .annotate(q_count=Count('questions'))
            .filter(q_count=0)
        )

    has_modules = modules_count > 0
    all_modules_filled = has_modules and not empty_modules
    all_tests_ready = not tests_without_questions

    checklist = [
        {'key': 'modules', 'label': 'Добавьте хотя бы один модуль',
         'hint': 'Модуль — это раздел курса, например «Неделя 1» или «Введение».',
         'done': has_modules},
        {'key': 'content', 'label': 'Наполните каждый модуль содержимым',
         'hint': 'В каждом модуле должен быть хотя бы один урок, тест, видео или материал.',
         'done': all_modules_filled, 'details': [m.title for m in empty_modules]},
        {'key': 'tests', 'label': 'Добавьте вопросы во все тесты',
         'hint': 'Тест без вопросов студенты пройти не смогут.',
         'done': all_tests_ready, 'details': [t.title for t in tests_without_questions]},
        {'key': 'publish', 'label': 'Опубликуйте курс',
         'hint': 'После публикации студенты смогут записаться по коду доступа.',
         'done': course.is_published},
    ]

    is_ready = has_modules and all_modules_filled and all_tests_ready

    if not has_modules:
        current_step = 1
    elif not is_ready or total_items == 0:
        current_step = 2
    else:
        current_step = 3 if not course.is_published else 4

    problems = []
    if not has_modules:
        problems.append('В курсе нет ни одного модуля. Добавьте хотя бы один модуль.')
    if empty_modules:
        titles = ', '.join(f'«{m.title}»' for m in empty_modules)
        problems.append(f'Пустые модули: {titles}. Добавьте в них содержимое или удалите их.')
    if tests_without_questions:
        titles = ', '.join(f'«{t.title}»' for t in tests_without_questions)
        problems.append(f'Тесты без вопросов: {titles}. Добавьте вопросы, иначе студенты не смогут их пройти.')

    return checklist, is_ready, current_step, problems


def get_filtered_students(request):
    course_id = request.GET.get('course')
    search = request.GET.get('search', '')
    status_filter = request.GET.get('status', '')
    sort_by = request.GET.get('sort', '-last_activity')

    if course_id:
        course = get_object_or_404(Course, pk=course_id, teacher=request.user)
        enrollments = CourseEnrollment.objects.filter(course=course).select_related('student')
    else:
        enrollments = CourseEnrollment.objects.filter(
            course__teacher=request.user
        ).select_related('student', 'course')

    students_data = []
    course_items_cache = {}
    for enrollment in enrollments:
        completed_lessons = ItemProgress.objects.filter(
            enrollment=enrollment,
            module_item__item_type='lesson',
            is_completed=True
        ).count()

        course_pk = enrollment.course_id
        if course_pk not in course_items_cache:
            course_items_cache[course_pk] = enrollment.course.get_total_items_count()
        total_items = course_items_cache[course_pk]
        completed_items = ItemProgress.objects.filter(
            enrollment=enrollment, is_completed=True
        ).count()
        progress = (completed_items / total_items * 100) if total_items > 0 else 0

        avg_score = _enrollment_avg_score(enrollment)
        last_activity = enrollment.last_accessed or enrollment.enrolled_at

        full_name = f"{enrollment.student.first_name} {enrollment.student.last_name}".strip()
        display_name = full_name or enrollment.student.username or '—'

        if enrollment.student.first_name:
            initials = enrollment.student.first_name[0]
        elif enrollment.student.username:
            initials = enrollment.student.username[0]
        else:
            initials = '?'
        initials = initials.upper()

        student_dict = {
            'id': enrollment.student.id,
            'name': display_name,
            'username': enrollment.student.username,
            'email': enrollment.student.email,
            'initials': initials,
            'avatar': _safe_avatar_url(enrollment.student),
            'progress': round(progress, 1),
            'avg_score': avg_score,
            'completed_lessons': completed_lessons,
            'last_activity': last_activity,
            'status': enrollment.status,
            'course_id': enrollment.course.id,
            'course_title': enrollment.course.title,
        }
        students_data.append(student_dict)

    if search:
        students_data = [s for s in students_data if search.lower() in s['name'].lower() or search.lower() in s['email'].lower()]

    if status_filter:
        students_data = [s for s in students_data if s['status'] == status_filter]

    if sort_by == 'name':
        students_data.sort(key=lambda x: x['name'])
    elif sort_by == '-progress':
        students_data.sort(key=lambda x: x['progress'], reverse=True)
    elif sort_by == '-avg_score':
        students_data.sort(key=lambda x: x['avg_score'], reverse=True)
    elif sort_by == '-completed_lessons':
        students_data.sort(key=lambda x: x['completed_lessons'], reverse=True)
    elif sort_by == 'status':
        students_data.sort(key=lambda x: x['status'])
    else:
        students_data.sort(key=lambda x: x['last_activity'] or datetime.min, reverse=True)

    return students_data


@login_required
def dashboard(request):
    user = request.user
    courses = Course.objects.filter(teacher=user)
    courses_count = courses.count()

    active_students = (
        CourseEnrollment.objects
        .filter(course__teacher=user)
        .values('student')
        .distinct()
        .count()
    )

    videos_count = ModuleItem.objects.filter(
        module__course__teacher=user,
        item_type='video',
    ).count()

    exercises_count = ModuleItem.objects.filter(
        module__course__teacher=user,
        item_type='exercise',
    ).count()

    context = {
        'courses': courses.order_by('-created_at')[:6],
        'modules_count': courses_count,
        'active_students': active_students,
        'videos_count': videos_count,
        'exercises_count': exercises_count,
        'unread_notifications_count': Notification.objects.filter(
            user=user, is_read=False
        ).count(),
    }
    return render(request, 'teachers/dashboard.html', context)


@login_required
def course_list(request):
    courses = Course.objects.filter(teacher=request.user).order_by('-created_at')
    paginator = Paginator(courses, 12)
    page = request.GET.get('page')
    courses = paginator.get_page(page)
    context = {
        'courses': courses,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_list.html', context)


@login_required
def course_create(request):
    if request.method == 'POST':
        form = CourseForm(request.POST, request.FILES)
        if form.is_valid():
            course = form.save(commit=False)
            course.teacher = request.user
            course.save()
            messages.success(request, f'Курс "{course.title}" успешно создан!')
            return redirect('teachers:course_builder', pk=course.pk)
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = CourseForm()
    context = {
        'form': form,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_form.html', context)


@login_required
def course_edit(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    if request.method == 'POST':
        form = CourseForm(request.POST, request.FILES, instance=course)
        if form.is_valid():
            if request.POST.get('remove_image') == '1':
                if course.image:
                    course.image.delete()
                course.image = None
            course = form.save()
            messages.success(request, f'Курс "{course.title}" обновлен!')
            return redirect('teachers:course_builder', pk=course.pk)
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = CourseForm(instance=course)
    context = {
        'form': form,
        'course': course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_form.html', context)


@login_required
def course_delete(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    if request.method == 'POST':
        title = course.title
        course.delete()
        messages.success(request, f'Курс "{title}" удален!')
        return redirect('teachers:course_list')
    context = {
        'course': course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_confirm_delete.html', context)


@login_required
def course_builder(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)

    modules = course.modules.prefetch_related(
        Prefetch(
            'items',
            queryset=ModuleItem.objects.select_related('review_setting').order_by('order')
        )
    ).order_by('order')

    active_live_lesson = (
        LiveLesson.objects.filter(course=course)
        .exclude(status=LiveLesson.STATUS_FINISHED)
        .first()
    )

    modules_list = list(modules)
    checklist, is_ready, current_step, _problems = _course_readiness(course, modules_list)

    context = {
        'course': course,
        'modules': modules_list,
        'active_live_lesson': active_live_lesson,
        'checklist': checklist,
        'course_is_ready': is_ready,
        'builder_step': current_step,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_builder.html', context)


@login_required
def course_preview(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    mode = getattr(course, 'unlock_mode', 'sequential')

    modules_qs = list(course.modules.order_by('order'))

    # Собираем все элементы модулей заранее, чтобы решить,
    # какие из них разблокированы в превью — по аналогии с course_learn.
    module_items_map = {}
    flat_ordered = []
    for module in modules_qs:
        items = list(module.items.all().order_by('order'))
        module_items_map[module.id] = items
        for item in items:
            flat_ordered.append(item)

    unlocked_item_ids = set()

    if mode == 'free':
        for item in flat_ordered:
            unlocked_item_ids.add(item.id)
    elif mode == 'module':
        # Открыт целиком первый модуль
        if modules_qs:
            first_module = modules_qs[0]
            for item in module_items_map.get(first_module.id, []):
                unlocked_item_ids.add(item.id)
    else:  # sequential
        # Открыт только самый первый элемент курса
        if flat_ordered:
            unlocked_item_ids.add(flat_ordered[0].id)

    # Элементы с флагом is_always_open открыты всегда
    for item in flat_ordered:
        if getattr(item, 'is_always_open', False):
            unlocked_item_ids.add(item.id)

    modules_data = []
    for module in modules_qs:
        items = module_items_map.get(module.id, [])

        module_items = []
        session_map = {}
        all_items_flat = []

        for item in items:
            is_unlocked = item.id in unlocked_item_ids

            item_data = {
                'id': item.id,
                'title': item.title,
                'item_type': item.item_type,
                'type_display': item.get_item_type_display(),
                'order': item.order,
                'is_completed': False,
                'is_started': False,
                'is_locked': not is_unlocked,
                'is_always_open': getattr(item, 'is_always_open', False),
                'points': item.get_points() if hasattr(item, 'get_points') else 10,
                'review_status': None,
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
                        'order': item.order,
                        'items': [],
                    }
                    session_map[session_id] = bucket
                bucket['items'].append(item_data)
            else:
                item_data['kind'] = 'item'
                module_items.append(item_data)

        session_entries = []
        for bucket in session_map.values():
            s_items = bucket['items']
            bucket['items_count'] = len(s_items)
            bucket['completed_count'] = 0
            bucket['is_completed'] = False
            bucket['is_started'] = False
            # Сессия открыта, если открыт её первый шаг (как в course_learn)
            next_step = next(iter(s_items), None)
            bucket['is_locked'] = bool(next_step and next_step['is_locked'])
            bucket['total_xp'] = sum(i['points'] for i in s_items)
            bucket['percent'] = 0
            session_entries.append(bucket)

        track = sorted(module_items + session_entries, key=lambda e: e['order'])

        modules_data.append({
            'id': module.id,
            'title': module.title,
            'order': module.order,
            'items': all_items_flat,
            'track': track,
            'items_count': len(all_items_flat),
            'completed_count': 0,
            'description': getattr(module, 'description', ''),
        })

    total_items = sum(m['items_count'] for m in modules_data)
    unlock_mode_labels = {
        'sequential': 'По порядку',
        'module': 'Свободно внутри модуля',
        'free': 'Свободный порядок',
    }

    context = {
        'course': course,
        'modules': modules_data,
        'total_items': total_items,
        'completed_items': 0,
        'progress_percent': 0,
        'is_completed': False,
        'unlock_mode': mode,
        'unlock_mode_label': unlock_mode_labels.get(mode, 'По порядку'),
    }
    return render(request, 'teachers/course_preview.html', context)


@login_required
def course_publish(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    if course.is_published:
        course.is_published = False
        course.save()
        messages.info(request, f'Курс "{course.title}" снят с публикации')
    else:
        modules_list = list(
            course.modules.prefetch_related(
                Prefetch('items', queryset=ModuleItem.objects.order_by('order'))
            ).order_by('order')
        )
        _checklist, is_ready, _step, problems = _course_readiness(course, modules_list)
        if not is_ready:
            for problem in problems:
                messages.error(request, problem)
        else:
            course.is_published = True
            course.save()
            messages.success(request, f'Курс "{course.title}" опубликован! Студенты могут записаться по коду доступа.')
    return redirect('teachers:course_builder', pk=course.pk)


@login_required
def course_progress_select(request):
    courses = Course.objects.filter(teacher=request.user).annotate(
        students_count=Count('enrollments', distinct=True)
    ).order_by('-created_at')
    context = {
        'courses': courses,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_progress_select.html', context)


@login_required
def course_progress_detail(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    enrollments = CourseEnrollment.objects.filter(course=course).select_related('student')
    total_students = enrollments.count()
    active_students = enrollments.filter(status='active').count()
    completed_course = enrollments.filter(status='completed').count()

    students_list = []
    total_items = course.get_total_items_count()
    all_scores = []
    all_progress = []
    risk_counts = {'behind': 0, 'at_risk': 0, 'on_track': 0, 'ahead': 0}
    for enrollment in enrollments:
        completed_items = ItemProgress.objects.filter(
            enrollment=enrollment, is_completed=True
        ).count()
        progress = (completed_items / total_items * 100) if total_items > 0 else 0
        all_progress.append(progress)
        risk = get_student_risk_status(progress)
        risk_counts[risk['status']] += 1
        avg_score = _enrollment_avg_score(enrollment)
        all_scores.append(avg_score)
        last_activity = ItemProgress.objects.filter(
            enrollment=enrollment
        ).order_by('-updated_at').first()

        if enrollment.student.first_name:
            initials = enrollment.student.first_name[0]
        elif enrollment.student.username:
            initials = enrollment.student.username[0]
        else:
            initials = '?'
        initials = initials.upper()

        students_list.append({
            'id': enrollment.student.id,
            'name': f"{enrollment.student.first_name} {enrollment.student.last_name}".strip()
                    or enrollment.student.username,
            'username': enrollment.student.username,
            'email': enrollment.student.email,
            'initials': initials,
            'avatar': _safe_avatar_url(enrollment.student),
            'progress': round(progress, 1),
            'completed_items': completed_items,
            'total_items': total_items,
            'avg_score': round(avg_score, 1),
            'status': risk['label'],
            'status_class': risk['status'],
            'status_icon': risk['icon'],
            'last_activity': last_activity.updated_at if last_activity else enrollment.last_accessed,
        })

    avg_progress = sum(all_progress) / len(all_progress) if all_progress else 0
    avg_score_overall = round(sum(all_scores) / len(all_scores), 1) if all_scores else 0

    sort_by = request.GET.get('sort', '-progress')
    if sort_by == 'name':
        students_list.sort(key=lambda x: x['name'])
    elif sort_by == '-score':
        students_list.sort(key=lambda x: x['avg_score'], reverse=True)
    elif sort_by == '-activity':
        students_list.sort(key=lambda x: x['last_activity'] or datetime.min, reverse=True)
    else:
        students_list.sort(key=lambda x: x['progress'], reverse=True)

    heatmap_grouped = {}
    modules = course.modules.prefetch_related('items').order_by('order')
    completed_by_item = dict(
        ItemProgress.objects.filter(enrollment__course=course, is_completed=True)
        .values_list('module_item_id')
        .annotate(c=Count('id'))
        .values_list('module_item_id', 'c')
    )
    for module in modules:
        items_data = []
        for item in module.items.all().order_by('order'):
            completed_count = completed_by_item.get(item.id, 0)
            percentage = (completed_count / total_students * 100) if total_students > 0 else 0
            items_data.append({
                'item_title': item.title,
                'item_type': item.item_type,
                'percentage': round(percentage),
                'completed': completed_count,
                'total': total_students,
            })
        if items_data:
            heatmap_grouped[module.title] = items_data

    weekly_data = _build_weekly_data(course, weeks=12)

    sparkline_activity = [w['total'] for w in weekly_data] if weekly_data else [0] * 12
    sparkline_active = [w['active_students'] for w in weekly_data] if weekly_data else [0] * 12

    context = {
        'course': course,
        'total_students': total_students,
        'active_students': active_students,
        'completed_course': completed_course,
        'avg_progress': round(avg_progress, 1),
        'avg_score': avg_score_overall,
        'risk_counts': risk_counts,
        'students': students_list[:100],
        'heatmap_grouped': heatmap_grouped,
        'weekly_data': weekly_data,
        'sparkline_activity': sparkline_activity,
        'sparkline_active': sparkline_active,
        'current_sort': sort_by,
        'unread_notifications_count': Notification.objects.filter(
            user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/course_progress_detail.html', context)


@login_required
def student_detail(request, student_id, course_id):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    student = get_object_or_404(User, pk=student_id)
    course = get_object_or_404(Course, pk=course_id, teacher=request.user)
    enrollment = get_object_or_404(CourseEnrollment, student=student, course=course)

    modules_data = []
    modules = course.modules.prefetch_related('items').order_by('order')
    total_items = 0
    completed_items = 0
    progress_map = {
        p.module_item_id: p
        for p in ItemProgress.objects.filter(enrollment=enrollment)
    }
    for module in modules:
        module_items = []
        for item in module.items.all().order_by('order'):
            total_items += 1
            progress = progress_map.get(item.id)
            is_completed = progress.is_completed if progress else False
            if is_completed:
                completed_items += 1
            item_score = _percent(progress.score) if progress else 0
            module_items.append({
                'id': item.id,
                'title': item.title,
                'type': item.item_type,
                'is_completed': is_completed,
                'score': item_score,
                'completed_at': progress.completed_at if progress else None,
                'attempts': progress.attempts if progress else 0,
            })
        modules_data.append({
            'title': module.title,
            'items': module_items,
            'completed_count': sum(1 for i in module_items if i['is_completed']),
            'total_count': len(module_items),
        })

    exercise_attempts = list(ExerciseAttempt.objects.filter(
        enrollment=enrollment
    ).select_related('exercise').order_by('-completed_at')[:20])
    for att in exercise_attempts:
        att.percent = _percent(att.percentage)

    test_attempts = TestAttempt.objects.filter(
        enrollment=enrollment
    ).select_related('test').order_by('-completed_at')[:20]

    score_timeline = []
    timeline_qs = ExerciseAttempt.objects.filter(
        enrollment=enrollment
    ).select_related('exercise').order_by('completed_at')[:30]
    for att in timeline_qs:
        score_timeline.append({
            'label': att.completed_at.strftime('%d.%m') if att.completed_at else '',
            'score': _percent(att.percentage),
            'title': att.exercise.title if att.exercise else '',
        })

    type_distribution = {'lesson': 0, 'exercise': 0, 'test': 0, 'video': 0, 'material': 0, 'other': 0}
    type_completed = {'lesson': 0, 'exercise': 0, 'test': 0, 'video': 0, 'material': 0, 'other': 0}
    for module in modules_data:
        for item in module['items']:
            key = item['type'] if item['type'] in type_distribution else 'other'
            type_distribution[key] += 1
            if item['is_completed']:
                type_completed[key] += 1

    full_name = f"{student.first_name} {student.last_name}".strip()
    display_name = full_name or student.username or '—'

    if student.first_name:
        initials = f"{student.first_name[:1]}{student.last_name[:1]}".upper() or student.first_name[:1].upper()
    elif student.username:
        initials = student.username[:1].upper()
    else:
        initials = '?'

    email = (student.email or '').strip()
    username = (student.username or '').strip()
    show_username = bool(username) and username.lower() != email.lower()

    context = {
        'student': student,
        'student_display_name': display_name,
        'student_initials': initials,
        'student_avatar_url': _safe_avatar_url(student),
        'student_username': username,
        'student_show_username': show_username,
        'course': course,
        'enrollment': enrollment,
        'modules_data': modules_data,
        'total_items': total_items,
        'completed_items': completed_items,
        'progress_percentage': round((completed_items / total_items * 100) if total_items > 0 else 0, 1),
        'avg_score': _enrollment_avg_score(enrollment),
        'exercise_attempts': exercise_attempts,
        'test_attempts': test_attempts,
        'score_timeline': score_timeline,
        'type_distribution': type_distribution,
        'type_completed': type_completed,
        'unread_notifications_count': Notification.objects.filter(
            user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/student_detail.html', context)


@login_required
@require_GET
def api_course_progress_data(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    enrollments = CourseEnrollment.objects.filter(course=course).select_related('student')
    total_students = enrollments.count()
    total_items = course.get_total_items_count()

    students_data = []
    all_scores = []
    all_progress = []
    risk_counts = {'behind': 0, 'at_risk': 0, 'on_track': 0, 'ahead': 0}
    for enrollment in enrollments:
        completed_items = ItemProgress.objects.filter(
            enrollment=enrollment, is_completed=True
        ).count()
        progress = (completed_items / total_items * 100) if total_items > 0 else 0
        all_progress.append(progress)
        risk = get_student_risk_status(progress)
        risk_counts[risk['status']] += 1
        avg_score = _enrollment_avg_score(enrollment)
        all_scores.append(avg_score)
        students_data.append({
            'id': enrollment.student.id,
            'name': f"{enrollment.student.first_name} {enrollment.student.last_name}".strip()
                    or enrollment.student.username,
            'progress': round(progress, 1),
            'completed_items': completed_items,
            'total_items': total_items,
            'avg_score': round(avg_score, 1),
            'status': risk['label'],
            'status_class': risk['status'],
            'last_activity': enrollment.last_accessed.isoformat() if enrollment.last_accessed else None,
        })

    avg_progress = sum(all_progress) / len(all_progress) if all_progress else 0
    avg_score_overall = round(sum(all_scores) / len(all_scores), 1) if all_scores else 0

    weekly_activity = _build_weekly_data(course, weeks=12)

    return JsonResponse({
        'success': True,
        'total_students': total_students,
        'active_students': enrollments.filter(status='active').count(),
        'avg_progress': round(avg_progress, 1),
        'avg_score': avg_score_overall,
        'risk_counts': risk_counts,
        'students': students_data,
        'weekly_activity': weekly_activity,
        'last_updated': timezone.now().isoformat(),
    })


@login_required
@require_GET
def api_course_stats(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    enrollments = CourseEnrollment.objects.filter(course=course)
    total_students = enrollments.count()
    avg_progress = enrollments.aggregate(Avg('progress_percent'))['progress_percent__avg'] or 0
    risk_counts = _course_risk_counts(enrollments)

    heatmap = []
    modules = course.modules.prefetch_related('items').order_by('order')
    completed_by_item = dict(
        ItemProgress.objects.filter(enrollment__course=course, is_completed=True)
        .values_list('module_item_id')
        .annotate(c=Count('id'))
        .values_list('module_item_id', 'c')
    )
    for module in modules:
        for item in module.items.all():
            completed_count = completed_by_item.get(item.id, 0)
            heatmap.append({
                'module': module.title[:25],
                'item': item.title[:30],
                'percentage': round((completed_count / total_students * 100) if total_students > 0 else 0),
            })
    return JsonResponse({
        'success': True,
        'total_students': total_students,
        'avg_progress': round(avg_progress, 1),
        'risk_counts': risk_counts,
        'heatmap': heatmap[:15],
    })


@login_required
def analytics(request):
    teacher = request.user
    courses = Course.objects.filter(teacher=teacher)

    total_students = CourseEnrollment.objects.filter(
        course__teacher=teacher).values('student').distinct().count()
    total_enrollments = CourseEnrollment.objects.filter(course__teacher=teacher).count()
    completed_courses = CourseEnrollment.objects.filter(
        course__teacher=teacher, status='completed').count()

    enrollments_by_day = _enrollments_by_day(teacher, days=30)

    test_attempts = TestAttempt.objects.filter(test__teacher=teacher)
    avg_test_score = test_attempts.aggregate(Avg('percentage'))['percentage__avg'] or 0

    avg_exercise_score = (
        ExerciseAttempt.objects
        .filter(exercise__teacher=teacher)
        .aggregate(Avg('percentage'))['percentage__avg'] or 0
    )

    course_stats = []
    for course in courses:
        enrollments_count = course.enrollments.count()
        completed_count = course.enrollments.filter(status='completed').count()
        avg_course_progress = course.enrollments.aggregate(
            Avg('progress_percent'))['progress_percent__avg'] or 0
        completion_rate = (completed_count / enrollments_count * 100) if enrollments_count > 0 else 0
        course_stats.append({
            'id': course.id,
            'title': course.title,
            'enrollments': enrollments_count,
            'completed': completed_count,
            'avg_progress': round(avg_course_progress, 1),
            'completion_rate': round(completion_rate, 1),
        })
    course_stats.sort(key=lambda x: x['enrollments'], reverse=True)

    top_students = []
    enrollments_qs = CourseEnrollment.objects.filter(
        course__teacher=teacher).select_related('student', 'course')
    course_items_cache = {}
    for enrollment in enrollments_qs:
        avg_score = _enrollment_avg_score(enrollment)
        course_pk = enrollment.course_id
        if course_pk not in course_items_cache:
            course_items_cache[course_pk] = enrollment.course.get_total_items_count()
        total_items = course_items_cache[course_pk]
        completed_items = ItemProgress.objects.filter(
            enrollment=enrollment, is_completed=True
        ).count()
        real_progress = (completed_items / total_items * 100) if total_items > 0 else 0
        top_students.append({
            'id': enrollment.student.id,
            'course_id': enrollment.course.id,
            'name': f"{enrollment.student.first_name} {enrollment.student.last_name}".strip()
                    or enrollment.student.username,
            'email': enrollment.student.email,
            'avatar': _safe_avatar_url(enrollment.student),
            'progress': round(real_progress, 1),
            'avg_score': round(avg_score, 1),
        })
    top_students.sort(key=lambda x: (x['progress'], x['avg_score']), reverse=True)
    top_students = top_students[:5]

    recent_activity = []
    activities = ItemProgress.objects.filter(
        enrollment__course__teacher=teacher, is_completed=True
    ).select_related('enrollment__student', 'module_item').order_by('-completed_at')[:8]
    for act in activities:
        recent_activity.append({
            'student_name': act.enrollment.student.get_full_name()
                            or act.enrollment.student.username,
            'target': act.module_item.title,
            'type': act.module_item.item_type,
            'timestamp': act.completed_at,
            'score': _percent(act.score),
        })

    completion_rate_overall = round(
        (completed_courses / total_enrollments * 100) if total_enrollments > 0 else 0, 1)

    sparkline_data = [d['count'] for d in enrollments_by_day]

    context = {
        'total_students': total_students,
        'total_enrollments': total_enrollments,
        'completed_courses': completed_courses,
        'completion_rate': completion_rate_overall,
        'total_courses': courses.count(),
        'enrollments_by_day': enrollments_by_day,
        'avg_test_score': round(avg_test_score),
        'avg_exercise_score': round(avg_exercise_score),
        'tests_count': Test.objects.filter(teacher=teacher).count(),
        'exercises_count': Exercise.objects.filter(teacher=teacher).count(),
        'course_stats': course_stats,
        'top_students': top_students,
        'recent_activity': recent_activity,
        'sparkline_data': sparkline_data,
        'unread_notifications_count': Notification.objects.filter(
            user=teacher, is_read=False).count(),
    }
    return render(request, 'teachers/analytics.html', context)


@login_required
@require_GET
def api_analytics_data(request):
    teacher = request.user

    total_students = CourseEnrollment.objects.filter(
        course__teacher=teacher).values('student').distinct().count()
    total_enrollments = CourseEnrollment.objects.filter(course__teacher=teacher).count()
    completed_courses = CourseEnrollment.objects.filter(
        course__teacher=teacher, status='completed').count()

    avg_test_score = TestAttempt.objects.filter(
        test__teacher=teacher).aggregate(Avg('percentage'))['percentage__avg'] or 0

    avg_exercise_score = (
        ExerciseAttempt.objects
        .filter(exercise__teacher=teacher)
        .aggregate(Avg('percentage'))['percentage__avg'] or 0
    )

    enrollments_by_day = _enrollments_by_day(teacher, days=30)

    course_stats = []
    for course in Course.objects.filter(teacher=teacher):
        enrollments_count = course.enrollments.count()
        completed_count = course.enrollments.filter(status='completed').count()
        completion_rate = (completed_count / enrollments_count * 100) if enrollments_count > 0 else 0
        course_stats.append({
            'title': course.title,
            'enrollments': enrollments_count,
            'completion_rate': round(completion_rate, 1),
        })
    course_stats.sort(key=lambda x: x['enrollments'], reverse=True)

    return JsonResponse({
        'success': True,
        'total_students': total_students,
        'total_enrollments': total_enrollments,
        'completed_courses': completed_courses,
        'avg_test_score': round(avg_test_score),
        'avg_exercise_score': round(avg_exercise_score),
        'enrollments_by_day': enrollments_by_day,
        'course_stats': course_stats,
        'last_updated': timezone.now().isoformat(),
    })


@login_required
@require_POST
def api_record_activity(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    student_id = request.POST.get('student_id')
    item_id = request.POST.get('item_id')
    activity_type = request.POST.get('type')
    if student_id and item_id:
        try:
            enrollment = CourseEnrollment.objects.get(course=course, student_id=student_id)
            module_item = ModuleItem.objects.get(pk=item_id, module__course=course)
            enrollment.last_accessed = timezone.now()
            enrollment.save(update_fields=['last_accessed'])
            today = timezone.now().date()
            week_start = today - timedelta(days=today.weekday())
            week_activity, created = WeeklyActivity.objects.get_or_create(
                course=course,
                week_start=week_start,
                defaults={
                    'lessons_completed': 0,
                    'exercises_completed': 0,
                    'tests_completed': 0,
                    'active_students_count': 0
                }
            )
            if activity_type == 'lesson':
                week_activity.lessons_completed += 1
            elif activity_type == 'exercise':
                week_activity.exercises_completed += 1
            elif activity_type == 'test':
                week_activity.tests_completed += 1
            week_activity.save()
            return JsonResponse({'success': True})
        except (CourseEnrollment.DoesNotExist, ModuleItem.DoesNotExist):
            return JsonResponse({'success': False, 'error': 'Объект не найден'}, status=404)
        except Exception:
            logger.exception('Ошибка записи активности: course=%s user=%s', pk, request.user.pk)
            return JsonResponse({'success': False, 'error': 'Не удалось записать активность'}, status=500)
    return JsonResponse({'success': False, 'error': 'Missing parameters'})


@login_required
def api_reorder_items(request, module_pk):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            items = data.get('items', [])
            with transaction.atomic():
                for item_data in items:
                    ModuleItem.objects.filter(
                        pk=int(item_data['id']),
                        module__course__teacher=request.user
                    ).update(order=int(item_data['order']))
            return JsonResponse({'success': True})
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return JsonResponse({'success': False, 'error': 'Некорректные данные'}, status=400)
        except Exception:
            logger.exception('Ошибка сортировки элементов модуля %s: user=%s', module_pk, request.user.pk)
            return JsonResponse({'success': False, 'error': 'Не удалось сохранить порядок'}, status=500)
    return JsonResponse({'success': False, 'error': 'Invalid method'})


@login_required
def api_module_add_item(request, module_pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid method'})
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)
    item_type = request.POST.get('item_type')
    content_id = request.POST.get('content_id')
    if not item_type or not content_id:
        return JsonResponse({'success': False, 'error': 'Missing parameters'})
    content_obj = None
    if item_type == 'lesson':
        content_obj = get_object_or_404(Lesson, pk=content_id, teacher=request.user)
    elif item_type == 'exercise':
        content_obj = get_object_or_404(Exercise, pk=content_id, teacher=request.user)
    elif item_type == 'test':
        content_obj = get_object_or_404(Test, pk=content_id, teacher=request.user)
    elif item_type == 'video':
        content_obj = get_object_or_404(Video, pk=content_id, teacher=request.user)
    elif item_type == 'material':
        content_obj = get_object_or_404(Material, pk=content_id, teacher=request.user)
    else:
        return JsonResponse({'success': False, 'error': 'Invalid item type'})
    existing = ModuleItem.objects.filter(
        module=module,
        item_type=item_type,
        **{item_type: content_obj}
    ).first()
    if existing:
        return JsonResponse({'success': False, 'error': 'This item already exists in the module'})
    max_order = module.items.aggregate(Max('order'))['order__max'] or 0
    item_kwargs = {
        'module': module,
        'item_type': item_type,
        'title': content_obj.title,
        'order': max_order + 1,
        item_type: content_obj
    }
    module_item = ModuleItem.objects.create(**item_kwargs)

    if item_type in ('exercise', 'test'):
        review_services.set_review_required(
            module_item,
            request.POST.get('requires_review') == 'on',
        )

    return JsonResponse({'success': True, 'message': f'Added "{content_obj.title}" to module'})


@login_required
def api_items_list(request, item_type):
    if item_type == 'lesson':
        items = list(Lesson.objects.filter(teacher=request.user).values('id', 'title', 'created_at'))
    elif item_type == 'exercise':
        items = list(Exercise.objects.filter(teacher=request.user).values('id', 'title', 'exercise_type', 'created_at'))
    elif item_type == 'test':
        items = list(Test.objects.filter(teacher=request.user).values('id', 'title', 'created_at'))
    elif item_type == 'video':
        items = list(Video.objects.filter(teacher=request.user).values('id', 'title', 'created_at'))
    elif item_type == 'material':
        items = list(Material.objects.filter(teacher=request.user).values('id', 'title', 'created_at'))
    else:
        items = []
    return JsonResponse({'items': items})


@login_required
def module_list(request):
    modules = Module.objects.filter(course__teacher=request.user).select_related('course').order_by('course__order', 'order')
    paginator = Paginator(modules, 20)
    page = request.GET.get('page')
    modules = paginator.get_page(page)
    context = {
        'modules': modules,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/module_list.html', context)


@login_required
def module_create(request):
    if request.method == 'POST':
        form = ModuleForm(request.POST, user=request.user)
        if form.is_valid():
            module = form.save()
            messages.success(request, f'Модуль "{module.title}" создан!')
            return redirect('teachers:course_builder', pk=module.course.pk)
    else:
        form = ModuleForm(user=request.user)
    context = {
        'form': form,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/module_form.html', context)


@login_required
def module_create_for_course(request, course_pk):
    course = get_object_or_404(Course, pk=course_pk, teacher=request.user)
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '')
        if title:
            max_order = course.modules.aggregate(Max('order'))['order__max'] or 0
            module = Module.objects.create(
                course=course,
                title=title,
                description=description,
                order=max_order + 1
            )
            messages.success(request, f'Модуль "{title}" создан!')
        else:
            messages.error(request, 'Введите название модуля')
    return redirect('teachers:course_builder', pk=course.pk)


@login_required
def module_detail(request, pk):
    module = get_object_or_404(Module, pk=pk, course__teacher=request.user)
    return redirect('teachers:course_builder', pk=module.course.pk)


@login_required
def module_edit(request, pk):
    module = get_object_or_404(Module, pk=pk, course__teacher=request.user)
    if request.method == 'POST':
        form = ModuleForm(request.POST, instance=module, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, f'Модуль "{module.title}" обновлен!')
            return redirect('teachers:course_builder', pk=module.course.pk)
    else:
        form = ModuleForm(instance=module, user=request.user)
    context = {
        'form': form,
        'module': module,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/module_form.html', context)


@login_required
def module_delete(request, pk):
    module = get_object_or_404(Module, pk=pk, course__teacher=request.user)
    course_pk = module.course.pk
    if request.method == 'POST':
        title = module.title
        trash.soft_delete(request.user, 'module', module.pk)
        messages.success(request, f'Модуль "{title}" перемещён в корзину.')
        return redirect('teachers:course_builder', pk=course_pk)
    context = {
        'module': module,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/module_confirm_delete.html', context)


@login_required
def module_item_edit(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, module__course__teacher=request.user)
    if item.item_type == 'lesson' and item.lesson:
        return redirect('teachers:lesson_edit', pk=item.lesson.pk)
    elif item.item_type == 'exercise' and item.exercise:
        url = reverse('teachers:exercise_edit', kwargs={'pk': item.exercise.pk})
        return redirect(f"{url}?module={item.module_id}")
    elif item.item_type == 'test' and item.test:
        url = reverse('teachers:test_edit', kwargs={'pk': item.test.pk})
        return redirect(f"{url}?module={item.module_id}")
    elif item.item_type == 'video' and item.video:
        return redirect('teachers:video_edit', pk=item.video.pk)
    elif item.item_type == 'material' and item.material:
        return redirect('teachers:material_edit', pk=item.material.pk)
    return redirect('teachers:course_builder', pk=item.module.course.pk)


@login_required
def delete_module_item(request, pk):
    item = get_object_or_404(ModuleItem, pk=pk, module__course__teacher=request.user)
    course_pk = item.module.course.pk
    if request.method == 'POST':
        title = item.title
        item.delete()
        messages.success(request, f'Элемент "{title}" удален!')
    return redirect('teachers:course_builder', pk=course_pk)


@login_required
def lesson_list(request):
    lessons = Lesson.objects.filter(teacher=request.user).order_by('-created_at')
    search = request.GET.get('search', '')
    if search:
        lessons = lessons.filter(Q(title__icontains=search) | Q(content__icontains=search))
    paginator = Paginator(lessons, 12)
    page = request.GET.get('page')
    lessons = paginator.get_page(page)
    context = {
        'lessons': lessons,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/lesson_list.html', context)


@login_required
def lesson_create(request):
    module_id = request.GET.get('module')
    module = None
    if module_id:
        module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '')
        summary = request.POST.get('summary', '')
        if not title:
            messages.error(request, 'Введите название урока')
            return redirect('teachers:lesson_create')

        lesson = Lesson.objects.create(
            teacher=request.user,
            title=title,
            content=content,
            summary=summary,
            order=int(request.POST.get('order', 0) or 0),
            is_published=request.POST.get('is_published') == 'on',
        )
        if request.FILES.get('featured_image'):
            lesson.featured_image = request.FILES['featured_image']
        if request.FILES.get('pdf_file'):
            lesson.pdf_file = request.FILES['pdf_file']
        if request.FILES.get('presentation_file'):
            lesson.presentation_file = request.FILES['presentation_file']
        if request.FILES.get('document_file'):
            lesson.document_file = request.FILES['document_file']
        lesson.save()

        messages.success(request, f'Урок "{title}" создан!')
        if module:
            max_order = module.items.aggregate(Max('order'))['order__max'] or 0
            ModuleItem.objects.create(
                module=module,
                item_type='lesson',
                title=lesson.title,
                order=max_order + 1,
                lesson=lesson
            )
            return redirect('teachers:course_builder', pk=module.course.pk)
        return redirect(f"{reverse('teachers:library')}?tab=lessons")

    context = {
        'module': module,
        'module_id': module_id,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/lesson_form.html', context)


@login_required
def lesson_detail(request, pk):
    lesson = get_object_or_404(Lesson, pk=pk, teacher=request.user)
    return redirect('teachers:lesson_edit', pk=pk)


@login_required
def lesson_edit(request, pk):
    lesson = get_object_or_404(Lesson, pk=pk, teacher=request.user)
    if request.method == 'POST':
        lesson.title = request.POST.get('title', '').strip()
        lesson.content = request.POST.get('content', '')
        lesson.summary = request.POST.get('summary', '')
        lesson.order = int(request.POST.get('order', 0) or 0)
        lesson.is_published = request.POST.get('is_published') == 'on'

        if request.POST.get('remove_featured_image') == '1' and lesson.featured_image:
            lesson.featured_image.delete(save=False)
            lesson.featured_image = None
        if request.POST.get('remove_pdf_file') == '1' and lesson.pdf_file:
            lesson.pdf_file.delete(save=False)
            lesson.pdf_file = None
        if request.POST.get('remove_presentation_file') == '1' and lesson.presentation_file:
            lesson.presentation_file.delete(save=False)
            lesson.presentation_file = None
        if request.POST.get('remove_document_file') == '1' and lesson.document_file:
            lesson.document_file.delete(save=False)
            lesson.document_file = None

        if request.FILES.get('featured_image'):
            if lesson.featured_image:
                lesson.featured_image.delete(save=False)
            lesson.featured_image = request.FILES['featured_image']
        if request.FILES.get('pdf_file'):
            if lesson.pdf_file:
                lesson.pdf_file.delete(save=False)
            lesson.pdf_file = request.FILES['pdf_file']
        if request.FILES.get('presentation_file'):
            if lesson.presentation_file:
                lesson.presentation_file.delete(save=False)
            lesson.presentation_file = request.FILES['presentation_file']
        if request.FILES.get('document_file'):
            if lesson.document_file:
                lesson.document_file.delete(save=False)
            lesson.document_file = request.FILES['document_file']

        lesson.save()
        messages.success(request, f'Урок "{lesson.title}" обновлен!')
        return redirect(f"{reverse('teachers:library')}?tab=lessons")
    context = {
        'lesson': lesson,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/lesson_form.html', context)


@login_required
def lesson_delete(request, pk):
    lesson = get_object_or_404(Lesson, pk=pk, teacher=request.user)
    if request.method == 'POST':
        title = lesson.title
        trash.soft_delete(request.user, 'lesson', lesson.pk)
        messages.success(request, f'Урок "{title}" перемещён в корзину.')
        return redirect('teachers:lesson_list')
    context = {
        'lesson': lesson,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/lesson_confirm_delete.html', context)


@login_required
def exercise_list(request):
    exercises = Exercise.objects.filter(teacher=request.user).order_by('-created_at')
    exercise_type = request.GET.get('exercise_type')
    if exercise_type:
        exercises = exercises.filter(exercise_type=exercise_type)
    search = request.GET.get('search', '')
    if search:
        exercises = exercises.filter(Q(title__icontains=search) | Q(description__icontains=search))
    paginator = Paginator(exercises, 12)
    page = request.GET.get('page')
    exercises = paginator.get_page(page)
    context = {
        'exercises': exercises,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/exercise_list.html', context)


@login_required
def exercise_type_select(request):
    module_id = request.GET.get('module')
    module = None
    if module_id:
        module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)
    context = {
        'module_id': module_id,
        'module': module,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/exercise_type_select.html', context)


@login_required
def exercise_create(request, exercise_type):
    module_id = request.GET.get('module')
    module = None
    if module_id:
        module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)
    lessons = Lesson.objects.filter(teacher=request.user).order_by('-created_at')
    exercise = None
    exercise_id = request.GET.get('exercise_id')
    if exercise_id:
        exercise = get_object_or_404(Exercise, pk=exercise_id, teacher=request.user)

    attached_words = []
    if exercise:
        attached_words = list(exercise.words.values('id', 'word', 'translation', 'transcription', 'part_of_speech'))

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '')
        time_limit = int(request.POST.get('time_limit', 0))
        requires_review = request.POST.get('requires_review') == 'on'

        if not title:
            messages.error(request, 'Введите название упражнения')
            back_url = reverse('teachers:exercise_create', kwargs={'exercise_type': exercise_type})
            query = {}
            if module_id:
                query['module'] = module_id
            if exercise_id:
                query['exercise_id'] = exercise_id
            if query:
                back_url = f"{back_url}?{urlencode(query)}"
            return redirect(back_url)

        config = {}
        if exercise_type == 'flashcards':
            fronts = request.POST.getlist('cards[][front]')
            backs = request.POST.getlist('cards[][back]')
            examples = request.POST.getlist('cards[][example]')
            cards = []
            for i in range(len(fronts)):
                if fronts[i] and backs[i]:
                    cards.append({
                        'front': fronts[i],
                        'back': backs[i],
                        'example': examples[i] if i < len(examples) else ''
                    })
            config = {'cards': cards}
        elif exercise_type == 'matching':
            left_items = request.POST.getlist('left_item[]')
            right_items = request.POST.getlist('right_item[]')
            pairs = []
            for i in range(len(left_items)):
                if left_items[i] and right_items[i]:
                    pairs.append({
                        'left': left_items[i],
                        'right': right_items[i]
                    })
            config = {'pairs': pairs}
        elif exercise_type == 'word_scramble':
            words = request.POST.getlist('word[]')
            hints = request.POST.getlist('hint[]')
            words_list = []
            for i in range(len(words)):
                if words[i]:
                    words_list.append({
                        'word': words[i],
                        'hint': hints[i] if i < len(hints) else ''
                    })
            config = {'words': words_list}
        elif exercise_type == 'sentence_builder':
            sentences = request.POST.getlist('sentence_text[]')
            translations = request.POST.getlist('sentence_translation[]')
            hints = request.POST.getlist('sentence_hint[]')
            sentences_data = []
            for i in range(len(sentences)):
                if sentences[i]:
                    sentences_data.append({
                        'text': sentences[i],
                        'translation': translations[i] if i < len(translations) else '',
                        'hint': hints[i] if i < len(hints) else ''
                    })
            config = {'sentences': sentences_data}
        elif exercise_type == 'fill_blanks':
            sentences = request.POST.getlist('fill_blanks_sentence[]')
            answers = request.POST.getlist('fill_blanks_answers[]')
            sentences_data = []
            for i in range(len(sentences)):
                if sentences[i]:
                    sentences_data.append({
                        'text': sentences[i],
                        'answer': answers[i] if i < len(answers) else ''
                    })
            config = {'sentences': sentences_data}
        elif exercise_type == 'listening':
            content_json = request.POST.get('content_json', '{}')
            try:
                data = json.loads(content_json)
                config = {
                    'audio_url': data.get('audio_url', ''),
                    'audio_file_id': data.get('audio_file_id', ''),
                    'transcript': data.get('transcript', ''),
                    'questions': data.get('questions', [])
                }
            except Exception:
                config = {'audio_url': '', 'audio_file_id': '', 'transcript': '', 'questions': []}
        elif exercise_type == 'speaking':
            content_json = request.POST.get('content_json', '{}')
            try:
                data = json.loads(content_json)
                config = {
                    'phrases': data.get('phrases', []),
                    'pronunciation_tips': data.get('pronunciation_tips', ''),
                    'language': data.get('language', 'en')
                }
            except Exception:
                config = {'phrases': [], 'pronunciation_tips': '', 'language': 'en'}

        if exercise:
            exercise.title = title
            exercise.description = description
            exercise.config = config
            exercise.time_limit = time_limit
            exercise.save()
            messages.success(request, f'Упражнение "{title}" обновлено!')
        else:
            exercise = Exercise.objects.create(
                teacher=request.user,
                title=title,
                description=description,
                exercise_type=exercise_type,
                config=config,
                time_limit=time_limit
            )
            messages.success(request, f'Упражнение "{title}" создано!')

        word_ids = request.POST.getlist('words[]')
        if word_ids:
            exercise.words.set(word_ids)
        else:
            exercise.words.clear()

        new_words_json = request.POST.get('new_words', '[]')
        if new_words_json:
            try:
                new_words = json.loads(new_words_json)
                for w in new_words:
                    word, created = get_or_create_word({
                        'word': w.get('text', ''),
                        'translation': w.get('translation', ''),
                        'transcription': w.get('transcription', ''),
                        'part_of_speech': w.get('part_of_speech', 'noun'),
                    }, user=request.user)
                    if word:
                        exercise.words.add(word)
            except json.JSONDecodeError:
                pass

        if module:
            module_item, item_created = ModuleItem.objects.get_or_create(
                module=module,
                exercise=exercise,
                defaults={
                    'item_type': 'exercise',
                    'title': exercise.title,
                    'order': (module.items.aggregate(Max('order'))['order__max'] or 0) + 1,
                }
            )
            if not item_created and module_item.title != exercise.title:
                module_item.title = exercise.title
                module_item.save(update_fields=['title'])
            review_services.set_review_required(module_item, requires_review)
            if item_created:
                messages.info(request, f'Упражнение добавлено в модуль "{module.title}"')
            return redirect('teachers:course_builder', pk=module.course.pk)

        if exercise_id:
            for mi in ModuleItem.objects.filter(exercise=exercise):
                review_services.set_review_required(mi, requires_review)

        return redirect(f"{reverse('teachers:library')}?tab=exercises")

    existing_config = exercise.config if exercise else {}
    existing_data = {}
    if exercise_type == 'flashcards':
        existing_data['cards'] = existing_config.get('cards', [])
    elif exercise_type == 'matching':
        existing_data['pairs'] = existing_config.get('pairs', [])
    elif exercise_type == 'word_scramble':
        existing_data['words'] = existing_config.get('words', [])
    elif exercise_type == 'sentence_builder':
        existing_data['sentences'] = existing_config.get('sentences', [])
    elif exercise_type == 'fill_blanks':
        existing_data['sentences'] = existing_config.get('sentences', [])
    elif exercise_type == 'listening':
        existing_data.update(existing_config)
    elif exercise_type == 'speaking':
        existing_data['phrases'] = existing_config.get('phrases', [])
        existing_data['pronunciation_tips'] = existing_config.get('pronunciation_tips', '')
        existing_data['language'] = existing_config.get('language', 'en')

    sample_data = get_sample_data_for_type(exercise_type)

    current_review_setting = None
    if exercise_id:
        if module:
            module_item = ModuleItem.objects.filter(module=module, exercise=exercise).first()
            if module_item:
                current_review_setting = review_services.get_review_required(module_item)
        else:
            module_items = list(ModuleItem.objects.filter(exercise=exercise))
            if module_items:
                current_review_setting = all(
                    review_services.get_review_required(mi) for mi in module_items
                )

    context = {
        'exercise_type': exercise_type,
        'exercise_type_display': dict(Exercise.EXERCISE_TYPE_CHOICES).get(exercise_type, exercise_type),
        'module': module,
        'module_id': module_id,
        'lessons': lessons,
        'exercise': exercise,
        'existing_data': existing_data,
        'sample_data': sample_data,
        'attached_words': attached_words,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
        'requires_review': current_review_setting,
    }
    template_name = f'teachers/exercise_{exercise_type}.html'
    return render(request, template_name, context)


@login_required
def exercise_edit(request, pk):
    exercise = get_object_or_404(Exercise, pk=pk, teacher=request.user)
    url = reverse('teachers:exercise_create', kwargs={'exercise_type': exercise.exercise_type})

    module_id = request.GET.get('module')
    if not module_id:
        module_item = ModuleItem.objects.filter(
            exercise=exercise, module__course__teacher=request.user
        ).select_related('module').first()
        if module_item:
            module_id = module_item.module_id

    params = {'exercise_id': exercise.pk}
    if module_id:
        params['module'] = module_id
    return redirect(f"{url}?{urlencode(params)}")


@login_required
def exercise_detail(request, pk):
    exercise = get_object_or_404(Exercise, pk=pk, teacher=request.user)
    config = exercise.config
    items = []
    if exercise.exercise_type == 'flashcards':
        items = config.get('cards', [])
    elif exercise.exercise_type == 'matching':
        items = config.get('pairs', [])
    elif exercise.exercise_type == 'word_scramble':
        items = config.get('words', [])
    elif exercise.exercise_type == 'sentence_builder':
        items = config.get('sentences', [])
    elif exercise.exercise_type == 'fill_blanks':
        items = config.get('sentences', [])
    elif exercise.exercise_type == 'listening':
        items = config.get('questions', [])
    elif exercise.exercise_type == 'speaking':
        items = config.get('phrases', [])
    context = {
        'exercise': exercise,
        'items': items,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/exercise_detail.html', context)


@login_required
def exercise_delete(request, pk):
    exercise = get_object_or_404(Exercise, pk=pk, teacher=request.user)
    if request.method == 'POST':
        title = exercise.title
        trash.soft_delete(request.user, 'exercise', exercise.pk)
        messages.success(request, f'Упражнение "{title}" перемещено в корзину.')
        return redirect('teachers:exercise_list')
    context = {
        'exercise': exercise,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/exercise_confirm_delete.html', context)


@login_required
def exercise_upload_audio(request):
    if request.method == 'POST':
        if not request.FILES.get('audio_file'):
            return JsonResponse({'success': False, 'error': 'Файл не выбран'})
        audio_file = request.FILES['audio_file']
        file_ext = audio_file.name.split('.')[-1].lower()
        allowed_extensions = ['mp3', 'wav', 'ogg', 'm4a', 'mp4', 'webm', 'flac']
        if file_ext not in allowed_extensions:
            return JsonResponse({
                'success': False,
                'error': f'Неподдерживаемый формат аудио. Разрешены: {", ".join(allowed_extensions)}. Ваш файл: .{file_ext}'
            })
        content_type = audio_file.content_type
        allowed_mime = ['audio/mpeg', 'audio/wav', 'audio/ogg', 'audio/mp4', 'audio/x-m4a', 'audio/webm']
        if content_type not in allowed_mime and file_ext not in ['mp3', 'wav']:
            logger.warning('Неожиданный MIME-тип %s для файла %s (user=%s)',
                           content_type, audio_file.name, request.user.pk)
        max_size = 50 * 1024 * 1024
        if audio_file.size > max_size:
            return JsonResponse({
                'success': False,
                'error': f'Файл слишком большой. Максимум 50 МБ. Ваш файл: {audio_file.size / (1024*1024):.1f} МБ'
            })
        unique_name = f"listening_{uuid.uuid4().hex[:12]}.{file_ext}"
        try:
            file_path = os.path.join('exercises', 'audio', unique_name)
            saved_path = default_storage.save(file_path, audio_file)
            audio_url = default_storage.url(saved_path)
            return JsonResponse({
                'success': True,
                'audio_url': audio_url,
                'file_id': saved_path,
                'file_name': unique_name,
                'file_size': audio_file.size,
                'file_type': file_ext
            })
        except Exception:
            logger.exception('Ошибка сохранения аудио упражнения: user=%s', request.user.pk)
            return JsonResponse({
                'success': False,
                'error': 'Ошибка при сохранении файла. Попробуйте ещё раз.'
            }, status=500)
    return JsonResponse({'success': False, 'error': 'Метод не поддерживается'})


@login_required
def exercise_delete_audio(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            file_path = (data.get('file_id') or '').strip()

            normalized = os.path.normpath(file_path).replace('\\', '/')
            if (not normalized.startswith('exercises/audio/')
                    or '..' in normalized.split('/')):
                logger.warning(
                    'Попытка удаления файла вне exercises/audio: user=%s path=%r',
                    request.user.pk, file_path)
                return JsonResponse({'success': False, 'error': 'Недопустимый путь к файлу'}, status=400)

            if default_storage.exists(normalized):
                default_storage.delete(normalized)
                return JsonResponse({'success': True})
            return JsonResponse({'success': False, 'error': 'File not found'})
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'success': False, 'error': 'Некорректный формат данных'}, status=400)
        except Exception:
            logger.exception('Ошибка удаления аудио упражнения: user=%s', request.user.pk)
            return JsonResponse({'success': False, 'error': 'Не удалось удалить файл'}, status=500)
    return JsonResponse({'success': False, 'error': 'Invalid method'})


@login_required
def test_list(request):
    tests = Test.objects.filter(teacher=request.user).order_by('-created_at')
    search = request.GET.get('search', '')
    if search:
        tests = tests.filter(Q(title__icontains=search) | Q(description__icontains=search))
    paginator = Paginator(tests, 12)
    page = request.GET.get('page')
    tests = paginator.get_page(page)
    context = {
        'tests': tests,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/test_list.html', context)


@login_required
def test_create(request):
    module_id = request.GET.get('module')
    module = None
    if module_id:
        module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)

    current_review_setting = None
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '')
        time_limit = int(request.POST.get('time_limit', 0))
        passing_score = int(request.POST.get('passing_score', 60))
        max_attempts = int(request.POST.get('max_attempts', 0))
        shuffle_questions = request.POST.get('shuffle_questions') == 'on'
        show_correct_answers = request.POST.get('show_correct_answers') == 'on'
        requires_review = request.POST.get('requires_review') == 'on'

        if not title:
            messages.error(request, 'Введите название теста')
            return redirect('teachers:test_create')
        test = Test.objects.create(
            teacher=request.user,
            title=title,
            description=description,
            time_limit=time_limit,
            passing_score=passing_score,
            max_attempts=max_attempts,
            shuffle_questions=shuffle_questions,
            show_correct_answers=show_correct_answers
        )
        if module:
            max_order = module.items.aggregate(Max('order'))['order__max'] or 0
            module_item = ModuleItem.objects.create(
                module=module,
                item_type='test',
                title=test.title,
                order=max_order + 1,
                test=test
            )
            review_services.set_review_required(module_item, requires_review)
            messages.success(request, f'Тест "{title}" создан! Теперь добавьте вопросы — это шаг 2 из 2.')
            url = reverse('teachers:test_questions', kwargs={'pk': test.pk})
            return redirect(f'{url}?course={module.course.pk}')
        messages.success(request, f'Тест "{title}" создан! Добавьте вопросы.')
        return redirect('teachers:test_questions', pk=test.pk)

    context = {
        'module': module,
        'module_id': module_id,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
        'requires_review': current_review_setting,
    }
    return render(request, 'teachers/test_form.html', context)


@login_required
def test_detail(request, pk):
    test = get_object_or_404(Test, pk=pk, teacher=request.user)
    questions = test.questions.prefetch_related('answers').order_by('order')
    context = {
        'test': test,
        'questions': questions,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/test_detail.html', context)


@login_required
def test_edit(request, pk):
    test = get_object_or_404(Test, pk=pk, teacher=request.user)
    builder_course = _get_builder_course(request)

    module_id = request.GET.get('module')
    module = None
    if module_id:
        try:
            module = Module.objects.get(pk=module_id, course__teacher=request.user)
        except Module.DoesNotExist:
            module = None

    if request.method == 'POST':
        test.title = request.POST.get('title', '').strip()
        test.description = request.POST.get('description', '')
        test.time_limit = int(request.POST.get('time_limit', 0))
        test.passing_score = int(request.POST.get('passing_score', 60))
        test.max_attempts = int(request.POST.get('max_attempts', 0))
        test.shuffle_questions = request.POST.get('shuffle_questions') == 'on'
        test.show_correct_answers = request.POST.get('show_correct_answers') == 'on'
        test.save()
        ModuleItem.objects.filter(test=test).update(title=test.title)

        requires_review = request.POST.get('requires_review') == 'on'
        if module:
            module_item, item_created = ModuleItem.objects.get_or_create(
                module=module,
                test=test,
                defaults={
                    'item_type': 'test',
                    'title': test.title,
                    'order': (module.items.aggregate(Max('order'))['order__max'] or 0) + 1,
                }
            )
            if not item_created and module_item.title != test.title:
                module_item.title = test.title
                module_item.save(update_fields=['title'])
            review_services.set_review_required(module_item, requires_review)
        else:
            for mi in ModuleItem.objects.filter(test=test):
                review_services.set_review_required(mi, requires_review)

        messages.success(request, f'Тест "{test.title}" сохранён.')
        url = reverse('teachers:test_questions', kwargs={'pk': test.pk})
        if builder_course:
            return redirect(f'{url}?course={builder_course.pk}')
        return redirect(url)

    current_review_setting = None
    if module:
        module_item = ModuleItem.objects.filter(module=module, test=test).first()
        if module_item:
            current_review_setting = review_services.get_review_required(module_item)
    else:
        module_items = list(ModuleItem.objects.filter(test=test))
        if module_items:
            current_review_setting = all(
                review_services.get_review_required(mi) for mi in module_items
            )

    context = {
        'test': test,
        'builder_course': builder_course,
        'module': module,
        'module_id': module_id,
        'requires_review': current_review_setting,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/test_form.html', context)


@login_required
def test_delete(request, pk):
    test = get_object_or_404(Test, pk=pk, teacher=request.user)
    if request.method == 'POST':
        title = test.title
        trash.soft_delete(request.user, 'test', test.pk)
        messages.success(request, f'Тест "{title}" перемещён в корзину.')
        return redirect('teachers:test_list')
    context = {
        'test': test,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/test_confirm_delete.html', context)


def _get_builder_course(request):
    course_id = request.GET.get('course')
    if not course_id:
        return None
    try:
        return Course.objects.get(pk=course_id, teacher=request.user)
    except (Course.DoesNotExist, ValueError):
        return None


@login_required
def test_questions(request, pk):
    test = get_object_or_404(Test, pk=pk, teacher=request.user)
    questions = test.questions.prefetch_related('answers').order_by('order')
    builder_course = _get_builder_course(request)
    context = {
        'test': test,
        'questions': questions,
        'builder_course': builder_course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/test_questions.html', context)


@login_required
def question_create(request, test_pk):
    test = get_object_or_404(Test, pk=test_pk, teacher=request.user)
    builder_course = _get_builder_course(request)
    course_suffix = f'?course={builder_course.pk}' if builder_course else ''
    if request.method == 'POST':
        question_type = request.POST.get('question_type', 'single')
        question_text = request.POST.get('question_text', '').strip()
        if not question_text:
            messages.error(request, 'Введите текст вопроса')
            url = reverse('teachers:question_create', kwargs={'test_pk': test.pk})
            return redirect(f'{url}{course_suffix}')
        max_order = test.questions.aggregate(Max('order'))['order__max'] or 0
        config = {}
        if question_type == 'fill_blank':
            blank_answers = request.POST.getlist('blank_answer[]')
            config = {'blanks': blank_answers}
        elif question_type == 'matching':
            left_items = request.POST.getlist('pair_left[]')
            right_items = request.POST.getlist('pair_right[]')
            pairs = []
            for i in range(len(left_items)):
                if left_items[i] and right_items[i]:
                    pairs.append({'left': left_items[i], 'right': right_items[i]})
            config = {'pairs': pairs}
        elif question_type == 'ordering':
            order_texts = request.POST.getlist('ordering_text[]')
            order_orders = request.POST.getlist('ordering_order[]')
            items = []
            for i in range(len(order_texts)):
                if order_texts[i]:
                    items.append({
                        'text': order_texts[i],
                        'order': int(order_orders[i]) if i < len(order_orders) and order_orders[i] else i + 1
                    })
            config = {'items': items}
        question = TestQuestion.objects.create(
            test=test,
            question_type=question_type,
            question_text=question_text,
            points=1,
            order=max_order + 1,
            config=config
        )
        if request.FILES.get('image'):
            question.image = request.FILES['image']
            question.save(update_fields=['image'])
        if question_type == 'text':
            correct_answer = request.POST.get('correct_answer', '')
            if correct_answer:
                TestAnswer.objects.create(question=question, answer_text=correct_answer, is_correct=True, order=0)
        elif question_type == 'true_false':
            true_false_answer = request.POST.get('true_false_answer', '')
            TestAnswer.objects.create(question=question, answer_text="Верно", is_correct=(true_false_answer == 'true'), order=0)
            TestAnswer.objects.create(question=question, answer_text="Неверно", is_correct=(true_false_answer == 'false'), order=1)
        elif question_type == 'single':
            answer_texts = request.POST.getlist('answer_text[]')
            correct_answer_list = request.POST.getlist('correct_answer')
            correct_answer_index = None
            for val in correct_answer_list:
                if val and val != '':
                    correct_answer_index = val
                    break
            for i, answer_text in enumerate(answer_texts):
                if answer_text.strip():
                    is_correct = (str(i) == correct_answer_index)
                    TestAnswer.objects.create(question=question, answer_text=answer_text.strip(), is_correct=is_correct, order=i)
        elif question_type == 'multiple':
            answer_texts = request.POST.getlist('answer_text[]')
            is_corrects = request.POST.getlist('is_correct[]')
            for i, answer_text in enumerate(answer_texts):
                if answer_text.strip():
                    is_correct = str(i) in is_corrects
                    TestAnswer.objects.create(question=question, answer_text=answer_text.strip(), is_correct=is_correct, order=i)
        elif question_type == 'fill_blank':
            blank_answers = request.POST.getlist('blank_answer[]')
            for i, answer in enumerate(blank_answers):
                if answer.strip():
                    TestAnswer.objects.create(question=question, answer_text=answer.strip(), is_correct=True, order=i)
        elif question_type == 'matching':
            left_items = request.POST.getlist('pair_left[]')
            right_items = request.POST.getlist('pair_right[]')
            for i, (left, right) in enumerate(zip(left_items, right_items)):
                if left and right:
                    TestAnswer.objects.create(question=question, answer_text=f"{left}→{right}", is_correct=True, order=i)
        elif question_type == 'ordering':
            order_texts = request.POST.getlist('ordering_text[]')
            order_orders = request.POST.getlist('ordering_order[]')
            for i, text in enumerate(order_texts):
                if text.strip():
                    order_val = order_orders[i] if i < len(order_orders) and order_orders[i] else i + 1
                    TestAnswer.objects.create(question=question, answer_text=text.strip(), is_correct=True, order=int(order_val))
        messages.success(request, 'Вопрос добавлен!')
        url = reverse('teachers:test_questions', kwargs={'pk': test.pk})
        return redirect(f'{url}{course_suffix}')
    context = {
        'test': test,
        'builder_course': builder_course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/question_form.html', context)


@login_required
def question_edit(request, pk):
    question = get_object_or_404(TestQuestion, pk=pk, test__teacher=request.user)
    test = question.test
    builder_course = _get_builder_course(request)
    course_suffix = f'?course={builder_course.pk}' if builder_course else ''
    if request.method == 'POST':
        question_type = request.POST.get('question_type', 'single')
        question_text = request.POST.get('question_text', '').strip()
        question.question_type = question_type
        question.question_text = question_text
        config = {}
        if question_type == 'fill_blank':
            blank_answers = request.POST.getlist('blank_answer[]')
            config = {'blanks': blank_answers}
        elif question_type == 'matching':
            left_items = request.POST.getlist('pair_left[]')
            right_items = request.POST.getlist('pair_right[]')
            pairs = []
            for i in range(len(left_items)):
                if left_items[i] and right_items[i]:
                    pairs.append({'left': left_items[i], 'right': right_items[i]})
            config = {'pairs': pairs}
        elif question_type == 'ordering':
            order_texts = request.POST.getlist('ordering_text[]')
            order_orders = request.POST.getlist('ordering_order[]')
            items = []
            for i in range(len(order_texts)):
                if order_texts[i]:
                    items.append({
                        'text': order_texts[i],
                        'order': int(order_orders[i]) if i < len(order_orders) and order_orders[i] else i + 1
                    })
            config = {'items': items}
        question.config = config
        if request.FILES.get('image'):
            question.image = request.FILES['image']
        question.save()
        question.answers.all().delete()
        if question_type == 'text':
            correct_answer = request.POST.get('correct_answer', '')
            if correct_answer:
                TestAnswer.objects.create(question=question, answer_text=correct_answer, is_correct=True, order=0)
        elif question_type == 'true_false':
            true_false_answer = request.POST.get('true_false_answer', '')
            TestAnswer.objects.create(question=question, answer_text="Верно", is_correct=(true_false_answer == 'true'), order=0)
            TestAnswer.objects.create(question=question, answer_text="Неверно", is_correct=(true_false_answer == 'false'), order=1)
        elif question_type == 'single':
            answer_texts = request.POST.getlist('answer_text[]')
            correct_answer_list = request.POST.getlist('correct_answer')
            correct_answer_index = None
            for val in correct_answer_list:
                if val and val != '':
                    correct_answer_index = val
                    break
            for i, answer_text in enumerate(answer_texts):
                if answer_text.strip():
                    is_correct = (str(i) == correct_answer_index)
                    TestAnswer.objects.create(question=question, answer_text=answer_text.strip(), is_correct=is_correct, order=i)
        elif question_type == 'multiple':
            answer_texts = request.POST.getlist('answer_text[]')
            is_corrects = request.POST.getlist('is_correct[]')
            for i, answer_text in enumerate(answer_texts):
                if answer_text.strip():
                    is_correct = str(i) in is_corrects
                    TestAnswer.objects.create(question=question, answer_text=answer_text.strip(), is_correct=is_correct, order=i)
        elif question_type == 'fill_blank':
            blank_answers = request.POST.getlist('blank_answer[]')
            for i, answer in enumerate(blank_answers):
                if answer.strip():
                    TestAnswer.objects.create(question=question, answer_text=answer.strip(), is_correct=True, order=i)
        elif question_type == 'matching':
            left_items = request.POST.getlist('pair_left[]')
            right_items = request.POST.getlist('pair_right[]')
            for i, (left, right) in enumerate(zip(left_items, right_items)):
                if left and right:
                    TestAnswer.objects.create(question=question, answer_text=f"{left}→{right}", is_correct=True, order=i)
        elif question_type == 'ordering':
            order_texts = request.POST.getlist('ordering_text[]')
            order_orders = request.POST.getlist('ordering_order[]')
            for i, text in enumerate(order_texts):
                if text.strip():
                    order_val = order_orders[i] if i < len(order_orders) and order_orders[i] else i + 1
                    TestAnswer.objects.create(question=question, answer_text=text.strip(), is_correct=True, order=int(order_val))
        messages.success(request, 'Вопрос обновлен!')
        url = reverse('teachers:test_questions', kwargs={'pk': test.pk})
        return redirect(f'{url}{course_suffix}')
    answers = []
    for answer in question.answers.all():
        answers.append({'text': answer.answer_text, 'is_correct': answer.is_correct})
    context = {
        'question': question,
        'test': test,
        'answers': answers,
        'config': question.config,
        'builder_course': builder_course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/question_form.html', context)


@login_required
def question_delete(request, pk):
    question = get_object_or_404(TestQuestion, pk=pk, test__teacher=request.user)
    test_pk = question.test.pk
    builder_course = _get_builder_course(request)
    course_suffix = f'?course={builder_course.pk}' if builder_course else ''
    if request.method == 'POST':
        question.delete()
        messages.success(request, 'Вопрос удален!')
    url = reverse('teachers:test_questions', kwargs={'pk': test_pk})
    return redirect(f'{url}{course_suffix}')


@login_required
def video_list(request):
    videos = Video.objects.filter(teacher=request.user).order_by('-created_at')
    for video in videos:
        if video.video_type == 'upload' and not video.is_processed and not video.processing_error:
            video.status_class = 'warning'
            video.status_text = 'Обработка...'
        elif video.processing_error:
            video.status_class = 'danger'
            video.status_text = 'Ошибка'
        elif video.is_processed and video.lesson_kind == 'language' and video.subtitle_status in ('pending', 'processing'):
            video.status_class = 'warning'
            video.status_text = 'Генерация субтитров...'
        elif video.is_processed and video.lesson_kind == 'language' and video.subtitle_status == 'error':
            video.status_class = 'danger'
            video.status_text = 'Ошибка субтитров'
        elif video.is_processed:
            video.status_class = 'success'
            video.status_text = 'Готово'
        else:
            video.status_class = 'secondary'
            video.status_text = 'Ожидание'
    search = request.GET.get('search', '')
    if search:
        videos = videos.filter(Q(title__icontains=search) | Q(description__icontains=search))
    paginator = Paginator(videos, 12)
    page = request.GET.get('page')
    videos = paginator.get_page(page)
    context = {
        'videos': videos,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/video_list.html', context)


@login_required
def video_create(request):
    module_id = request.GET.get('module')
    module = None
    if module_id:
        module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '')
        video_type = request.POST.get('video_type', 'youtube')
        video_url = request.POST.get('video_url', '')
        duration = int(request.POST.get('duration', 0))
        post_module_id = request.POST.get('module_id')
        lesson_kind = request.POST.get('lesson_kind', 'regular')
        audio_language = request.POST.get('audio_language', 'auto')
        if lesson_kind != 'language' or video_type != 'upload':
            lesson_kind = 'regular'
            audio_language = ''
        if not title:
            messages.error(request, 'Введите название видео')
            return redirect('teachers:video_create')
        video = Video.objects.create(
            teacher=request.user,
            title=title,
            description=description,
            video_type=video_type,
            video_url=video_url,
            duration=duration,
            is_processed=(video_type != 'upload'),
            lesson_kind=lesson_kind,
            audio_language=audio_language,
            subtitle_status='pending' if lesson_kind == 'language' else 'none'
        )
        if request.FILES.get('thumbnail'):
            video.thumbnail = request.FILES['thumbnail']
            video.save()
        if video_type == 'upload' and request.FILES.get('video_file'):
            video_file = request.FILES['video_file']
            if video_file.size > 500 * 1024 * 1024:
                messages.error(request, 'Файл слишком большой. Максимальный размер: 500 МБ')
                video.delete()
                return redirect('teachers:video_create')
            video.video_file = video_file
            video.save()
            thread = threading.Thread(target=process_uploaded_video, args=(video,))
            thread.daemon = True
            thread.start()
            if video.lesson_kind == 'language':
                messages.info(request, 'Видео загружено. Идёт сжатие и генерация субтитров — это может занять несколько минут.')
            else:
                messages.info(request, 'Видео загружено. Сжатие происходит в фоновом режиме. Через несколько минут видео будет доступно.')
        else:
            messages.success(request, f'Видео "{title}" создано!')
        target_module = module or (get_object_or_404(Module, pk=post_module_id, course__teacher=request.user) if post_module_id else None)
        if target_module:
            max_order = target_module.items.aggregate(Max('order'))['order__max'] or 0
            ModuleItem.objects.create(
                module=target_module,
                item_type='video',
                title=video.title,
                order=max_order + 1,
                video=video
            )
            messages.info(request, f'Видео добавлено в модуль "{target_module.title}"')
            return redirect('teachers:course_builder', pk=target_module.course.pk)
        return redirect('teachers:video_list')
    context = {
        'module': module,
        'module_id': module_id,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/video_form.html', context)


@login_required
def video_edit(request, pk):
    video = get_object_or_404(Video, pk=pk, teacher=request.user)
    if request.method == 'POST':
        video.title = request.POST.get('title', '').strip()
        video.description = request.POST.get('description', '')
        video.video_type = request.POST.get('video_type', 'youtube')
        video.video_url = request.POST.get('video_url', '')

        old_kind = video.lesson_kind
        lesson_kind = request.POST.get('lesson_kind', 'regular')
        audio_language = request.POST.get('audio_language', 'auto')
        if video.video_type != 'upload' or lesson_kind != 'language':
            lesson_kind = 'regular'
            audio_language = ''
        video.lesson_kind = lesson_kind
        video.audio_language = audio_language

        start_transcription = False
        if lesson_kind == 'language' and old_kind != 'language':
            if video.transcript:
                video.subtitle_status = 'ready'
            else:
                video.subtitle_status = 'pending'
                start_transcription = True
        elif lesson_kind != 'language':
            video.subtitle_status = 'none'

        if request.FILES.get('thumbnail'):
            if video.thumbnail:
                video.thumbnail.delete()
            video.thumbnail = request.FILES['thumbnail']
        if request.POST.get('remove_thumbnail') == '1':
            if video.thumbnail:
                video.thumbnail.delete()
            video.thumbnail = None
        video.save()

        if start_transcription and (video.compressed_video or video.video_file):
            from .services.transcription import transcribe_video
            thread = threading.Thread(target=transcribe_video, args=(video,))
            thread.daemon = True
            thread.start()
            messages.success(request, f'Видео "{video.title}" обновлено! Запущена генерация субтитров — это может занять несколько минут.')
        else:
            messages.success(request, f'Видео "{video.title}" обновлено!')
        return redirect('teachers:video_list')
    context = {
        'video': video,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/video_form.html', context)


@login_required
def video_delete(request, pk):
    video = get_object_or_404(Video, pk=pk, teacher=request.user)
    if request.method == 'POST':
        title = video.title
        trash.soft_delete(request.user, 'video', video.pk)
        messages.success(request, f'Видео "{title}" перемещено в корзину.')
        return redirect('teachers:video_list')
    context = {
        'video': video,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/video_confirm_delete.html', context)


@login_required
def video_upload_ajax(request):
    if request.method == 'POST' and request.FILES.get('video_file'):
        video_file = request.FILES['video_file']
        if video_file.size > 500 * 1024 * 1024:
            return JsonResponse({
                'success': False,
                'error': 'Файл слишком большой. Максимальный размер: 500 МБ'
            })
        title = request.POST.get('title', video_file.name)
        description = request.POST.get('description', '')
        duration = int(request.POST.get('duration', 0))
        module_id = request.POST.get('module_id')
        lesson_kind = request.POST.get('lesson_kind', 'regular')
        audio_language = request.POST.get('audio_language', 'auto')
        if lesson_kind != 'language':
            lesson_kind = 'regular'
            audio_language = ''
        video = Video.objects.create(
            teacher=request.user,
            title=title,
            description=description,
            video_type='upload',
            video_file=video_file,
            duration=duration,
            is_processed=False,
            lesson_kind=lesson_kind,
            audio_language=audio_language,
            subtitle_status='pending' if lesson_kind == 'language' else 'none'
        )
        if request.FILES.get('thumbnail'):
            video.thumbnail = request.FILES['thumbnail']
            video.save()
        target_module = None
        if module_id:
            try:
                target_module = Module.objects.get(pk=module_id, course__teacher=request.user)
                max_order = target_module.items.aggregate(Max('order'))['order__max'] or 0
                ModuleItem.objects.create(
                    module=target_module,
                    item_type='video',
                    title=video.title,
                    order=max_order + 1,
                    video=video
                )
            except Module.DoesNotExist:
                pass
        thread = threading.Thread(target=process_uploaded_video, args=(video,))
        thread.daemon = True
        thread.start()
        redirect_url = None
        if target_module:
            redirect_url = f'/teacher/courses/{target_module.course.pk}/builder/'
        return JsonResponse({
            'success': True,
            'video_id': video.pk,
            'video_title': video.title,
            'message': 'Видео загружено. Сжатие выполняется в фоновом режиме.',
            'redirect_url': redirect_url
        })
    return JsonResponse({'success': False, 'error': 'No file uploaded'})


@login_required
def check_video_status(request, pk):
    video = get_object_or_404(Video, pk=pk, teacher=request.user)
    return JsonResponse({
        'success': True,
        'is_processed': video.is_processed,
        'duration': video.get_duration_formatted(),
        'file_size_mb': video.get_file_size_mb(),
        'has_error': bool(video.processing_error),
        'error': video.processing_error,
        'lesson_kind': video.lesson_kind,
        'subtitle_status': video.subtitle_status,
        'subtitle_error': video.subtitle_error,
        'is_fully_ready': video.is_processed and (
            video.lesson_kind != 'language' or video.subtitle_status in ('ready', 'error')
        ),
    })


@login_required
def video_subtitles_edit(request, pk):
    video = get_object_or_404(Video, pk=pk, teacher=request.user)

    if request.method == 'POST':
        try:
            segments = json.loads(request.POST.get('segments_json', '[]'))
        except (ValueError, TypeError):
            messages.error(request, 'Не удалось прочитать субтитры. Попробуйте ещё раз.')
            return redirect('teachers:video_subtitles_edit', pk=pk)

        new_transcript = []
        for seg in segments:
            try:
                start = max(0.0, float(seg.get('start', 0)))
                end = max(start, float(seg.get('end', 0)))
                text = str(seg.get('text', '')).strip()
            except (ValueError, TypeError):
                continue
            if not text:
                continue
            old_words = seg.get('original_words') or []
            old_text = ' '.join(w.get('w', '') for w in old_words).strip()
            if old_words and old_text == text:
                words = old_words
            else:
                tokens = text.split()
                dur = (end - start) / len(tokens) if tokens else 0
                words = [
                    {
                        'w': tok,
                        's': round(start + i * dur, 3),
                        'e': round(start + (i + 1) * dur, 3),
                    }
                    for i, tok in enumerate(tokens)
                ]
            new_transcript.append({
                'start': round(start, 3),
                'end': round(end, 3),
                'text': text,
                'words': words,
            })

        new_transcript.sort(key=lambda s: s['start'])
        video.transcript = new_transcript
        if new_transcript:
            video.subtitle_status = 'ready'
            video.subtitle_error = ''
        video.save(update_fields=['transcript', 'subtitle_status', 'subtitle_error', 'updated_at'])
        messages.success(request, 'Субтитры сохранены!')
        return redirect(f"{reverse('teachers:library')}?tab=videos")

    context = {
        'video': video,
        'transcript_json': json.dumps(video.transcript or [], ensure_ascii=False),
    }
    return render(request, 'teachers/video_subtitles.html', context)


@login_required
def video_subtitles_regenerate(request, pk):
    video = get_object_or_404(Video, pk=pk, teacher=request.user)
    if request.method == 'POST':
        if not (video.compressed_video or video.video_file):
            messages.error(request, 'У видео нет файла — субтитры сгенерировать нельзя.')
            return redirect('teachers:video_subtitles_edit', pk=pk)
        video.subtitle_status = 'pending'
        video.subtitle_error = ''
        video.save(update_fields=['subtitle_status', 'subtitle_error', 'updated_at'])
        from .services.transcription import transcribe_video
        thread = threading.Thread(target=transcribe_video, args=(video,))
        thread.daemon = True
        thread.start()
        messages.info(request, 'Генерация субтитров запущена заново. Обновите страницу через пару минут.')
    return redirect('teachers:video_subtitles_edit', pk=pk)


@login_required
def material_categories(request):
    categories = MaterialCategory.objects.all().order_by('order')

    for category in categories:
        category.materials_count = TeacherMaterial.objects.filter(
            category=category,
            teacher=request.user,
            is_published=True
        ).count()

    context = {
        'categories': categories,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_categories.html', context)


@login_required
def material_category_detail(request, slug):
    category = get_object_or_404(MaterialCategory, slug=slug)
    materials = TeacherMaterial.objects.filter(
        category=category,
        teacher=request.user,
        is_published=True
    ).order_by('-created_at')

    paginator = Paginator(materials, 12)
    page = request.GET.get('page')
    materials = paginator.get_page(page)

    context = {
        'category': category,
        'materials': materials,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_category_detail.html', context)


@login_required
def material_upload(request):
    if request.method == 'POST':
        form = TeacherMaterialForm(request.POST, request.FILES)
        if form.is_valid():
            material = form.save(commit=False)
            material.teacher = request.user
            material.save()
            messages.success(request, f'Материал "{material.title}" успешно загружен!')
            return redirect('teachers:material_category_detail', slug=material.category.slug)
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = TeacherMaterialForm()

    context = {
        'form': form,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_upload.html', context)


@login_required
def material_edit(request, pk):
    material = get_object_or_404(TeacherMaterial, pk=pk, teacher=request.user)

    if request.method == 'POST':
        form = TeacherMaterialForm(request.POST, request.FILES, instance=material)
        if form.is_valid():
            if 'file' in request.FILES:
                if material.file:
                    material.file.delete()
            form.save()
            messages.success(request, f'Материал "{material.title}" обновлен!')
            return redirect('teachers:material_category_detail', slug=material.category.slug)
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = TeacherMaterialForm(instance=material)

    context = {
        'form': form,
        'material': material,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_upload.html', context)


@login_required
def material_delete(request, pk):
    material = get_object_or_404(TeacherMaterial, pk=pk, teacher=request.user)
    category_slug = material.category.slug

    if request.method == 'POST':
        title = material.title
        trash.soft_delete(request.user, 'material', material.pk)
        messages.success(request, f'Материал "{title}" перемещён в корзину.')
        return redirect('teachers:material_category_detail', slug=category_slug)

    context = {
        'material': material,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_confirm_delete.html', context)


@login_required
def material_download(request, pk):
    material = get_object_or_404(TeacherMaterial, pk=pk, teacher=request.user)
    material.downloads_count += 1
    material.save(update_fields=['downloads_count'])

    if material.file:
        response = FileResponse(material.file.open('rb'), as_attachment=True, filename=material.file.name.split('/')[-1])
        return response

    messages.error(request, 'Файл не найден')
    return redirect('teachers:material_category_detail', slug=material.category.slug)


@login_required
def material_select_for_module(request, module_pk):
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)
    categories = MaterialCategory.objects.all().order_by('order')

    categories_with_materials = []
    for category in categories:
        materials = list(TeacherMaterial.objects.filter(
            category=category,
            teacher=request.user,
            is_published=True
        ))
        categories_with_materials.append({
            'id': category.id,
            'name': category.name,
            'slug': category.slug,
            'description': category.description,
            'icon': category.icon,
            'materials': materials,
            'materials_count': len(materials),
        })

    context = {
        'module': module,
        'categories': categories_with_materials,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/material_select_for_module.html', context)


@login_required
@require_POST
def material_add_to_module(request):
    module_id = request.POST.get('module_id')
    material_id = request.POST.get('material_id')

    module = get_object_or_404(Module, pk=module_id, course__teacher=request.user)
    material = get_object_or_404(TeacherMaterial, pk=material_id, teacher=request.user)

    existing = ModuleItem.objects.filter(
        module=module,
        item_type='material',
        teacher_material=material
    ).first()

    if existing:
        return JsonResponse({'success': False, 'error': 'Этот материал уже добавлен в модуль'})

    max_order = module.items.aggregate(Max('order'))['order__max'] or 0

    ModuleItem.objects.create(
        module=module,
        item_type='material',
        title=material.title,
        order=max_order + 1,
        teacher_material=material
    )

    return JsonResponse({'success': True, 'message': f'Материал "{material.title}" добавлен в модуль'})


@login_required
def student_progress(request):
    courses = Course.objects.filter(teacher=request.user)
    selected_course_id = request.GET.get('course')
    selected_course = None

    if selected_course_id:
        selected_course = get_object_or_404(Course, pk=selected_course_id, teacher=request.user)

    students_data = get_filtered_students(request)

    total_students = len(students_data)
    active_students = len([s for s in students_data if s['last_activity'] and s['last_activity'].date() == timezone.now().date()])
    avg_completion = sum(s['progress'] for s in students_data) / total_students if total_students > 0 else 0
    avg_score = sum(s['avg_score'] for s in students_data) / total_students if total_students > 0 else 0

    top_students = sorted(students_data, key=lambda x: x['progress'], reverse=True)[:5]

    recent_activity = []
    activities = ItemProgress.objects.filter(
        enrollment__course__teacher=request.user,
        is_completed=True
    ).select_related('enrollment__student', 'module_item').order_by('-completed_at')[:10]

    for act in activities:
        recent_activity.append({
            'student_name': act.enrollment.student.get_full_name() or act.enrollment.student.username,
            'action': 'завершил',
            'target': act.module_item.title,
            'type': act.module_item.item_type,
            'timestamp': act.completed_at,
            'score': _percent(act.score),
        })

    paginator = Paginator(students_data, 20)
    page = request.GET.get('page')
    page_obj = paginator.get_page(page)

    context = {
        'students': page_obj,
        'page_obj': page_obj,
        'total_students': total_students,
        'active_students': active_students,
        'avg_completion': avg_completion,
        'avg_score': avg_score,
        'top_students': top_students,
        'recent_activity': recent_activity,
        'modules': courses,
        'course_id': selected_course_id,
        'course': selected_course,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/student_progress.html', context)


@login_required
def export_student_progress(request):
    import csv
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    students = get_filtered_students(request)
    fmt = request.GET.get('format', 'xlsx')

    HEADERS = [
        ('Студент', 28),
        ('Email', 30),
        ('Прогресс, %', 13),
        ('Средний балл', 14),
        ('Пройдено уроков', 16),
        ('Последняя активность', 20),
        ('Статус', 12),
        ('Курс', 25),
    ]

    STATUS_LABELS = {
        'active': 'Активен',
        'completed': 'Завершил',
        'inactive': 'Неактивен',
    }

    def _fmt_last_activity(dt):
        if not dt:
            return '—'
        try:
            local = timezone.localtime(dt)
        except (ValueError, AttributeError):
            local = dt
        return local.strftime('%d.%m.%Y %H:%M')

    if fmt == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        filename = f'students_progress_{datetime.now():%Y%m%d_%H%M}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([h for h, _ in HEADERS])
        for s in students:
            writer.writerow([
                s.get('name', ''),
                s.get('email', ''),
                round(float(s.get('progress', 0)), 1),
                round(float(s.get('avg_score', 0)), 1),
                s.get('completed_lessons', 0),
                _fmt_last_activity(s.get('last_activity')),
                STATUS_LABELS.get(s.get('status', ''), '—'),
                s.get('course_title', ''),
            ])
        return response

    wb = Workbook()
    ws = wb.active
    ws.title = 'Прогресс студентов'

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    title = ws.cell(row=1, column=1, value='Отчёт: прогресс студентов')
    title.font = Font(name='Calibri', size=14, bold=True, color='191927')
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(HEADERS))
    sub = ws.cell(row=2, column=1, value=f'Сформирован {datetime.now():%d.%m.%Y %H:%M}')
    sub.font = Font(name='Calibri', size=10, color='6F7787')

    header_row = 4
    thin = Side(style='thin', color='E9EAEF')
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ACCENT = '6D5AE6'
    HEADER_BG = 'F1EEFE'

    for col, (label, width) in enumerate(HEADERS, start=1):
        cell = ws.cell(row=header_row, column=col, value=label)
        cell.font = Font(name='Calibri', size=10, bold=True, color=ACCENT)
        cell.fill = PatternFill('solid', fgColor=HEADER_BG)
        cell.alignment = Alignment(horizontal='left', vertical='center')
        cell.border = cell_border
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[header_row].height = 22

    row = header_row + 1
    for s in students:
        values = [
            s.get('name', ''),
            s.get('email', ''),
            round(float(s.get('progress', 0)), 1),
            round(float(s.get('avg_score', 0)), 1),
            s.get('completed_lessons', 0),
            _fmt_last_activity(s.get('last_activity')),
            STATUS_LABELS.get(s.get('status', ''), '—'),
            s.get('course_title', ''),
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.font = Font(name='Calibri', size=10)
            cell.border = cell_border
            if col in (3, 4, 5):
                cell.alignment = Alignment(horizontal='center')
        row += 1

    ws.auto_filter.ref = f'A{header_row}:{get_column_letter(len(HEADERS))}{max(row - 1, header_row)}'
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f'students_progress_{datetime.now():%Y%m%d_%H%M}.xlsx'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response


@login_required
def export_analytics_overview(request):
    """
    Экспорт общей аналитики преподавателя: сводка по его курсам,
    а не список студентов. Форматы: xlsx (по умолчанию) и csv.
    """
    import csv
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    teacher = request.user
    fmt = request.GET.get('format', 'xlsx')

    courses = Course.objects.filter(teacher=teacher).order_by('-created_at')

    rows = []
    for course in courses:
        enrollments = CourseEnrollment.objects.filter(course=course)
        total = enrollments.count()
        completed = enrollments.filter(status='completed').count()
        active = enrollments.filter(status='active').count()
        avg_progress = enrollments.aggregate(Avg('progress_percent'))['progress_percent__avg'] or 0
        completion_rate = (completed / total * 100) if total > 0 else 0

        per_student = [_enrollment_avg_score(e) for e in enrollments.select_related('student')]
        avg_score = round(sum(per_student) / len(per_student), 1) if per_student else 0

        rows.append({
            'title': course.title,
            'published': 'Да' if course.is_published else 'Нет',
            'total': total,
            'active': active,
            'completed': completed,
            'avg_progress': round(avg_progress, 1),
            'avg_score': avg_score,
            'completion_rate': round(completion_rate, 1),
        })

    HEADERS = [
        ('Курс', 32),
        ('Опубликован', 13),
        ('Студентов', 12),
        ('Активных', 12),
        ('Завершили', 12),
        ('Ср. прогресс, %', 16),
        ('Ср. балл', 12),
        ('Завершаемость, %', 17),
    ]

    if fmt == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        filename = f'analytics_overview_{datetime.now():%Y%m%d_%H%M}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([h for h, _ in HEADERS])
        for r in rows:
            writer.writerow([
                r['title'], r['published'], r['total'], r['active'],
                r['completed'], r['avg_progress'], r['avg_score'], r['completion_rate'],
            ])
        return response

    wb = Workbook()
    ws = wb.active
    ws.title = 'Аналитика по курсам'

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    title = ws.cell(row=1, column=1, value='Отчёт: аналитика по курсам')
    title.font = Font(name='Calibri', size=14, bold=True, color='191927')
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(HEADERS))
    sub = ws.cell(row=2, column=1, value=f'Сформирован {datetime.now():%d.%m.%Y %H:%M}')
    sub.font = Font(name='Calibri', size=10, color='6F7787')

    header_row = 4
    thin = Side(style='thin', color='E9EAEF')
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ACCENT = '6D5AE6'
    HEADER_BG = 'F1EEFE'

    for col, (label, width) in enumerate(HEADERS, start=1):
        cell = ws.cell(row=header_row, column=col, value=label)
        cell.font = Font(name='Calibri', size=10, bold=True, color=ACCENT)
        cell.fill = PatternFill('solid', fgColor=HEADER_BG)
        cell.alignment = Alignment(horizontal='left', vertical='center')
        cell.border = cell_border
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[header_row].height = 22

    row = header_row + 1
    for r in rows:
        values = [
            r['title'], r['published'], r['total'], r['active'],
            r['completed'], r['avg_progress'], r['avg_score'], r['completion_rate'],
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.font = Font(name='Calibri', size=10)
            cell.border = cell_border
            if col in (3, 4, 5, 6, 7, 8):
                cell.alignment = Alignment(horizontal='center')
        row += 1

    ws.auto_filter.ref = f'A{header_row}:{get_column_letter(len(HEADERS))}{max(row - 1, header_row)}'
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f'analytics_overview_{datetime.now():%Y%m%d_%H%M}.xlsx'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response


# ===========================================================================
# УВЕДОМЛЕНИЯ
# ===========================================================================
# Единая модель уведомлений для всех ролей: students.Notification.
# Импорт вверху файла. View ниже работают с той же таблицей,
# что виджет в topbar и другие части приложения.

@login_required
def notifications(request):
    notifications_list = Notification.objects.filter(user=request.user).order_by('-created_at')
    paginator = Paginator(notifications_list, 20)
    page = request.GET.get('page')
    notifications_page = paginator.get_page(page)

    # Намеренно НЕ помечаем всё прочитанным при открытии страницы:
    # это делает либо кнопка "Отметить все как прочитанные",
    # либо клик по отдельному уведомлению.
    context = {
        'notifications': notifications_page,
        'unread_notifications_count': Notification.objects.filter(
            user=request.user, is_read=False
        ).count(),
    }
    return render(request, 'teachers/notifications.html', context)


@login_required
@require_POST
def notification_mark_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])
    return JsonResponse({'success': True})


@login_required
@require_POST
def notification_delete(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    notification.delete()
    return JsonResponse({'success': True})


@login_required
@require_POST
def notifications_delete_all(request):
    Notification.objects.filter(user=request.user).delete()
    return JsonResponse({'success': True, 'message': 'Все уведомления удалены'})


@login_required
@require_POST
def notifications_mark_all_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'success': True})


# ===========================================================================
# НАСТРОЙКИ
# ===========================================================================

@login_required
def settings_view(request):
    from users.models import UserSettings
    settings, created = UserSettings.objects.get_or_create(user=request.user)
    if request.method == 'POST':
        if 'profile_submit' in request.POST:
            user = request.user
            user.first_name = request.POST.get('first_name', '')
            user.last_name = request.POST.get('last_name', '')
            user.email = request.POST.get('email', '')
            user.phone = request.POST.get('phone', '')
            user.specialization = request.POST.get('specialization', '')
            user.bio = request.POST.get('bio', '')
            user.telegram = request.POST.get('telegram', '')
            user.vk = request.POST.get('vk', '')
            user.instagram = request.POST.get('instagram', '')
            user.youtube = request.POST.get('youtube', '')
            user.email_notifications = request.POST.get('email_notifications') == 'on'
            user.telegram_notifications = request.POST.get('telegram_notifications') == 'on'
            user.new_student_notify = request.POST.get('new_student_notify') == 'on'
            user.test_complete_notify = request.POST.get('test_complete_notify') == 'on'
            if request.FILES.get('avatar'):
                if user.avatar:
                    user.avatar.delete()
                user.avatar = request.FILES['avatar']
            if request.POST.get('remove_avatar') == '1':
                if user.avatar:
                    user.avatar.delete()
                user.avatar = None
            user.save()
            messages.success(request, 'Настройки профиля сохранены!')
            return redirect('teachers:settings')
        elif 'visual_submit' in request.POST:
            theme = request.POST.get('theme', 'dark')
            font_size = int(request.POST.get('font_size', 16))
            language = request.POST.get('language', 'ru')
            settings.theme = theme
            settings.font_size = font_size
            settings.language = language
            settings.save()
            messages.success(request, 'Настройки внешнего вида сохранены!')
            return redirect('teachers:settings')
    context = {
        'settings': settings,
        'unread_notifications_count': Notification.objects.filter(user=request.user, is_read=False).count(),
    }
    return render(request, 'teachers/settings.html', context)