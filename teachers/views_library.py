"""
Новые view: библиотека контента, дублирование, история версий,
API уведомлений (виджет) и экспорт курса в PDF (печатная версия).

Подключаются в teachers/urls.py как `views_library`.

ВАЖНО: уведомления хранятся в единой модели students.Notification —
той же, что используется виджетом в topbar и другими частями проекта.
"""

import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST, require_GET

from .models import (
    Course, Module, ModuleItem, Lesson, Exercise, Test, Video,
    Material, TeacherMaterial, ContentVersion,
)
from .services import duplication, versioning, trash
from students.models import Notification  # ЕДИНАЯ модель уведомлений


# ---------------------------------------------------------------------------
# Библиотека контента
# ---------------------------------------------------------------------------

LIBRARY_TABS = ['lessons', 'exercises', 'tests', 'videos', 'materials', 'modules', 'trash']


@login_required
def library(request):
    """Единая библиотека контента преподавателя с вкладками."""
    tab = request.GET.get('tab', 'lessons')
    if tab not in LIBRARY_TABS:
        tab = 'lessons'
    search = request.GET.get('q', '').strip()

    user = request.user
    counts = {
        'lessons': Lesson.objects.filter(teacher=user).count(),
        'exercises': Exercise.objects.filter(teacher=user).count(),
        'tests': Test.objects.filter(teacher=user).count(),
        'videos': Video.objects.filter(teacher=user).count(),
        'materials': TeacherMaterial.objects.filter(teacher=user).count(),
        'modules': Module.objects.filter(course__teacher=user).count(),
    }

    # --- Вкладка «Корзина»: своя ветка, без пагинатора моделей ---
    if tab == 'trash':
        trash.purge_expired(user=user)
        trash_entries = trash.list_trash(user)
        if search:
            trash_entries = [e for e in trash_entries if search.lower() in e['title'].lower()]
        counts['trash'] = len(trash_entries)
        context = {
            'tab': tab,
            'search': search,
            'counts': counts,
            'trash_entries': trash_entries,
            'trash_retention_days': trash.TRASH_RETENTION_DAYS,
            'courses': [],
            'unread_notifications_count': Notification.objects.filter(user=user, is_read=False).count(),
        }
        return render(request, 'teachers/library.html', context)

    counts['trash'] = sum(
        model.all_objects.dead().filter(**{owner: user}).count()
        for model, owner, _ in trash.TRASH_REGISTRY.values()
    )

    if tab == 'lessons':
        qs = Lesson.objects.filter(teacher=user).annotate(
            usage_count=Count('moduleitem__module__course', distinct=True)
        )
    elif tab == 'exercises':
        qs = Exercise.objects.filter(teacher=user).annotate(
            usage_count=Count('moduleitem__module__course', distinct=True)
        )
    elif tab == 'tests':
        qs = Test.objects.filter(teacher=user).annotate(
            usage_count=Count('moduleitem__module__course', distinct=True)
        )
    elif tab == 'videos':
        qs = Video.objects.filter(teacher=user).annotate(
            usage_count=Count('moduleitem__module__course', distinct=True)
        )
    elif tab == 'materials':
        qs = TeacherMaterial.objects.filter(teacher=user).annotate(
            usage_count=Count('moduleitem__module__course', distinct=True)
        )
    else:  # modules
        qs = Module.objects.filter(course__teacher=user).select_related('course').annotate(
            items_count=Count('items', distinct=True)
        )

    if search:
        qs = qs.filter(title__icontains=search)

    qs = qs.order_by('-created_at') if tab != 'modules' else qs.order_by('course__order', 'order')

    paginator = Paginator(qs, 18)
    page_obj = paginator.get_page(request.GET.get('page'))

    item_field_map = {
        'lessons': 'lesson',
        'exercises': 'exercise',
        'tests': 'test',
        'videos': 'video',
        'materials': 'teacher_material',
    }
    trash_type_map = {
        'lessons': 'lesson', 'exercises': 'exercise', 'tests': 'test',
        'videos': 'video', 'materials': 'material', 'modules': 'module',
    }
    for item in page_obj.object_list:
        item.delete_url = reverse(
            'teachers:trash_delete',
            kwargs={'content_type': trash_type_map[tab], 'pk': item.pk},
        )

    if tab in item_field_map:
        field = item_field_map[tab]
        for item in page_obj.object_list:
            item.usage_courses = list(
                Course.objects.filter(**{f'modules__items__{field}': item})
                .distinct()
                .values_list('title', flat=True)
            )

    courses = Course.objects.filter(teacher=user).order_by('order', '-created_at')

    context = {
        'tab': tab,
        'search': search,
        'counts': counts,
        'page_obj': page_obj,
        'items': page_obj.object_list,
        'courses': courses,
        'unread_notifications_count': Notification.objects.filter(user=user, is_read=False).count(),
    }
    return render(request, 'teachers/library.html', context)


@login_required
@require_POST
def reorder_lessons(request, module_pk):
    """Изменение порядка элементов модуля перетаскиванием (страница модуля)."""
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)
    try:
        data = json.loads(request.body)
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'error': 'Некорректные данные'}, status=400)
    for entry in data.get('lessons', []):
        ModuleItem.objects.filter(pk=entry.get('id'), module=module).update(order=entry.get('order', 0))
    return JsonResponse({'success': True})


@login_required
@require_POST
def module_toggle_publish(request, module_pk):
    """Переключить публикацию модуля."""
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)
    module.is_published = not module.is_published
    module.save(update_fields=['is_published'])
    return JsonResponse({'success': True, 'is_published': module.is_published})


@login_required
@require_GET
def api_course_modules(request, course_pk):
    """Список модулей курса — для модалки «Добавить в курс»."""
    course = get_object_or_404(Course, pk=course_pk, teacher=request.user)
    modules = list(course.modules.order_by('order').values('id', 'title'))
    return JsonResponse({'modules': modules})


@login_required
@require_POST
def api_module_copy_to_course(request, module_pk):
    """Скопировать модуль (со всем составом) в выбранный курс."""
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)
    course_id = request.POST.get('course_id')
    if not course_id:
        return JsonResponse({'success': False, 'error': 'Не указан курс'})
    target_course = get_object_or_404(Course, pk=course_id, teacher=request.user)
    new_module = duplication.duplicate_module(module, target_course=target_course)
    versioning.create_snapshot(
        target_course, request.user,
        comment=f'Добавлен модуль «{new_module.title}» из библиотеки',
    )
    return JsonResponse({
        'success': True,
        'message': f'Модуль «{module.title}» скопирован в курс «{target_course.title}»',
        'module_id': new_module.id,
    })


# ---------------------------------------------------------------------------
# Дублирование
# ---------------------------------------------------------------------------

@login_required
@require_POST
def _rate_limit(request, action, limit, window_seconds):
    """Простой rate limiter на Django cache."""
    key = f'rl:{action}:{request.user.pk}'
    current = cache.get_or_set(key, 0, timeout=window_seconds)
    if current >= limit:
        return True
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
    return False


# ---------------------------------------------------------------------------
# Корзина
# ---------------------------------------------------------------------------

def _trash_response(request, success, message, status=200):
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'success': success, 'message': message}, status=status)
    if success:
        messages.success(request, message)
    else:
        messages.error(request, message)
    return redirect(request.META.get('HTTP_REFERER') or reverse('teachers:library'))


@login_required
@require_POST
def trash_delete(request, content_type, pk):
    """Переместить объект в корзину (мягкое удаление)."""
    try:
        removed = trash.soft_delete(request.user, content_type, pk)
    except trash.TrashError as e:
        return _trash_response(request, False, str(e), status=400)
    msg = 'Перемещено в корзину.'
    if removed:
        msg += f' Убрано из курсов: {removed}.'
    return _trash_response(request, True, msg)


@login_required
@require_POST
def trash_restore(request, content_type, pk):
    """Восстановить объект из корзины."""
    try:
        obj = trash.restore(request.user, content_type, pk)
    except trash.TrashError as e:
        return _trash_response(request, False, str(e), status=400)
    return _trash_response(request, True, f'«{obj.title}» восстановлен в библиотеку.')


@login_required
@require_POST
def trash_hard_delete(request, content_type, pk):
    """Удалить объект из корзины навсегда."""
    try:
        trash.hard_delete(request.user, content_type, pk)
    except trash.TrashError as e:
        return _trash_response(request, False, str(e), status=400)
    return _trash_response(request, True, 'Удалено навсегда.')


def duplicate_content(request, content_type, pk):
    """POST /teachers/duplicate/<type>/<pk>/ — дублировать урок/упражнение/тест/модуль/курс."""
    user = request.user

    limits = {'course': (5, 60), 'module': (10, 60)}
    limit, window = limits.get(content_type, (20, 60))
    if _rate_limit(request, f'duplicate:{content_type}', limit, window):
        return JsonResponse(
            {'success': False, 'error': 'Слишком много операций дублирования. Подождите минуту.'},
            status=429,
        )

    if content_type == 'lesson':
        obj = get_object_or_404(Lesson, pk=pk, teacher=user)
        new_obj = duplication.duplicate_lesson(obj, user)
        edit_url = reverse('teachers:lesson_edit', args=[new_obj.pk])
    elif content_type == 'exercise':
        obj = get_object_or_404(Exercise, pk=pk, teacher=user)
        new_obj = duplication.duplicate_exercise(obj, user)
        edit_url = reverse('teachers:exercise_edit', args=[new_obj.pk])
    elif content_type == 'test':
        obj = get_object_or_404(Test, pk=pk, teacher=user)
        new_obj = duplication.duplicate_test(obj, user)
        edit_url = reverse('teachers:test_edit', args=[new_obj.pk])
    elif content_type == 'module':
        obj = get_object_or_404(Module, pk=pk, course__teacher=user)
        new_obj = duplication.duplicate_module(obj)
        edit_url = reverse('teachers:course_builder', args=[new_obj.course.pk])
        versioning.create_snapshot(
            new_obj.course, user, comment=f'Дублирован модуль «{obj.title}»',
        )
    elif content_type == 'course':
        obj = get_object_or_404(Course, pk=pk, teacher=user)
        new_obj = duplication.duplicate_course(obj, user)
        edit_url = reverse('teachers:course_builder', args=[new_obj.pk])
    else:
        return JsonResponse({'success': False, 'error': 'Неизвестный тип контента'})

    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    if is_ajax:
        return JsonResponse({
            'success': True,
            'message': f'Создана копия «{new_obj.title}»',
            'edit_url': edit_url,
            'id': new_obj.pk,
        })
    messages.success(request, f'Создана копия «{new_obj.title}»')
    return redirect(edit_url)


# ---------------------------------------------------------------------------
# История версий
# ---------------------------------------------------------------------------

def _check_version_access(request, content_type, object_id):
    """Возвращает объект, если пользователь — владелец, иначе None."""
    model_map = {
        'lesson': (Lesson, {'teacher': request.user}),
        'exercise': (Exercise, {'teacher': request.user}),
        'test': (Test, {'teacher': request.user}),
        'module': (Module, {'course__teacher': request.user}),
        'course': (Course, {'teacher': request.user}),
    }
    if content_type not in model_map:
        return None
    model, filters = model_map[content_type]
    return model.objects.filter(pk=object_id, **filters).first()


@login_required
@require_GET
def api_versions_list(request, content_type, object_id):
    obj = _check_version_access(request, content_type, object_id)
    if obj is None:
        return JsonResponse({'success': False, 'error': 'Объект не найден'}, status=404)
    versions = ContentVersion.objects.filter(
        content_type=content_type, object_id=object_id
    ).select_related('created_by')[:ContentVersion.MAX_VERSIONS_PER_OBJECT]
    return JsonResponse({
        'success': True,
        'versions': [
            {
                'id': v.id,
                'comment': v.comment or 'Изменение',
                'created_at': v.created_at.strftime('%d.%m.%Y %H:%M'),
                'created_by': v.created_by.get_full_name() or v.created_by.username,
            }
            for v in versions
        ],
    })


@login_required
@require_GET
def api_version_detail(request, pk):
    version = get_object_or_404(ContentVersion, pk=pk)
    if versioning.get_owner(version) != request.user:
        return JsonResponse({'success': False, 'error': 'Нет доступа'}, status=403)
    return JsonResponse({
        'success': True,
        'version': {
            'id': version.id,
            'content_type': version.content_type,
            'comment': version.comment,
            'created_at': version.created_at.strftime('%d.%m.%Y %H:%M'),
            'snapshot': version.snapshot,
        },
    })


@login_required
@require_POST
def api_version_restore(request, pk):
    version = get_object_or_404(ContentVersion, pk=pk)
    if versioning.get_owner(version) != request.user:
        return JsonResponse({'success': False, 'error': 'Нет доступа'}, status=403)
    try:
        versioning.restore_version(version, request.user)
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})
    return JsonResponse({
        'success': True,
        'message': f'Выполнен откат к версии от {version.created_at:%d.%m.%Y %H:%M}',
    })


# ---------------------------------------------------------------------------
# Уведомления: API для виджета в topbar
# ---------------------------------------------------------------------------
# Единая модель students.Notification — та же, что на странице
# /teacher/notifications/ (views.notifications) и в других частях проекта.

@login_required
@require_GET
def api_notifications_list(request):
    page_num = request.GET.get('page', 1)
    qs = Notification.objects.filter(user=request.user).order_by('-created_at')
    paginator = Paginator(qs, 15)
    page = paginator.get_page(page_num)
    return JsonResponse({
        'success': True,
        'unread_count': qs.filter(is_read=False).count(),
        'has_next': page.has_next(),
        'next_page': page.next_page_number() if page.has_next() else None,
        'notifications': [
            {
                'id': n.id,
                'title': n.title,
                'message': n.message,
                'type': n.notification_type,
                'is_read': n.is_read,
                'link': n.link,
                'created_at': n.created_at.strftime('%d.%m.%Y %H:%M'),
            }
            for n in page.object_list
        ],
    })


@login_required
@require_POST
def api_notifications_mark_all_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'success': True})


@login_required
def notifications_redirect(request):
    """Совместимость: старый URL теперь открывает страницу уведомлений."""
    return redirect('teachers:notifications')


# ---------------------------------------------------------------------------
# Экспорт курса в PDF (печатная версия)
# ---------------------------------------------------------------------------

_BLANK_RE = re.compile(r'\[[^\]]*\]')


def _mask_blanks(text):
    """Заменяет [ответ] в тексте на прочерк — чтобы ответ не печатался ученику."""
    return _BLANK_RE.sub('__________', text)


def _normalize_exercise_items(exercise, include_answers=False):
    """Приводит задания упражнения (JSON config) к единому виду для печати."""
    cfg = exercise.config or {}
    ex_type = exercise.exercise_type
    result = []

    def _s(value):
        return str(value).strip() if value else ''

    def _row(prompt='', answer='', extra='', options=None, is_match=False):
        return {'prompt': prompt, 'answer': answer, 'extra': extra,
                'options': options or [], 'is_match': is_match}

    def _opt_text(o):
        if isinstance(o, dict):
            return _s(o.get('text')) or _s(o.get('option')) or _s(o.get('value'))
        return _s(o)

    def _opt_correct(o):
        return isinstance(o, dict) and bool(o.get('correct') or o.get('is_correct'))

    if ex_type == 'flashcards':
        for c in cfg.get('cards', []):
            result.append(_row(_s(c.get('front')), _s(c.get('back')), _s(c.get('example'))))
    elif ex_type == 'matching':
        for p in cfg.get('pairs', []):
            result.append(_row(_s(p.get('left')), _s(p.get('right')), is_match=True))
    elif ex_type == 'word_scramble':
        for w in cfg.get('words', []):
            word = _s(w.get('word'))
            scrambled = ' '.join(sorted(word.upper())) if word else ''
            prompt = f'Соберите слово из букв: {scrambled}'
            hint = _s(w.get('hint'))
            result.append(_row(prompt, word, hint and f'Подсказка: {hint}'))
    elif ex_type == 'sentence_builder':
        for s in cfg.get('sentences', []):
            text = _s(s.get('text'))
            words = ' / '.join(sorted(text.split())) if text else ''
            prompt = f'Составьте предложение из слов: {words}'
            extra = _s(s.get('translation')) and f'Перевод: {_s(s.get("translation"))}'
            result.append(_row(prompt, text, extra))
    elif ex_type == 'fill_blanks':
        for s in cfg.get('sentences', []):
            raw = _s(s.get('text'))
            answer = _s(s.get('answer'))
            if not answer:
                answer = ', '.join(m.strip('[]') for m in _BLANK_RE.findall(raw))
            result.append(_row(_mask_blanks(raw), answer))
    elif ex_type in ('listening', 'multiple_choice'):
        for q in cfg.get('questions', []):
            if isinstance(q, dict):
                prompt = _s(q.get('question')) or _s(q.get('text'))
                raw_options = q.get('options') or q.get('answers') or []
                options = [_opt_text(o) for o in raw_options if _opt_text(o)]
                answer = _s(q.get('correct_answer')) or _s(q.get('answer'))
                if not answer:
                    correct = [_opt_text(o) for o in raw_options if _opt_correct(o)]
                    answer = ', '.join(correct)
                result.append(_row(prompt, answer, options=options))
            else:
                result.append(_row(_s(q)))
    elif ex_type == 'speaking':
        for ph in cfg.get('phrases', []):
            if isinstance(ph, dict):
                result.append(_row(_s(ph.get('phrase')) or _s(ph.get('text')), _s(ph.get('translation'))))
            else:
                result.append(_row(_s(ph)))

    return [r for r in result if r['prompt'] or r['answer']]


@login_required
def course_export(request, pk):
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    include_answers = request.GET.get('answers') == '1'
    worksheet = request.GET.get('mode') == 'worksheet'
    if worksheet:
        include_answers = False

    total_max_points = 0

    modules = []
    for module in course.modules.prefetch_related('items').order_by('order'):
        items = []
        for item in module.items.order_by('order'):
            if worksheet and item.item_type not in ('test', 'exercise'):
                continue
            content_obj = item.get_content_object()
            entry = {
                'item': item,
                'type': item.item_type,
                'lesson': None,
                'test': None,
                'exercise': None,
                'video': None,
                'material': None,
            }
            if item.item_type == 'lesson' and content_obj:
                entry['lesson'] = content_obj
            elif item.item_type == 'test' and content_obj:
                entry['test'] = content_obj
                questions = []
                for q in content_obj.questions.prefetch_related('answers').order_by('order'):
                    q_data = {
                        'question': q,
                        'text_display': q.question_text if include_answers else _mask_blanks(q.question_text or ''),
                        'answers': list(q.answers.order_by('order')),
                        'blanks': [],
                        'blank_count': 0,
                        'pairs': [],
                        'match_bank': [],
                        'ordering_items': [],
                    }
                    cfg = q.config or {}
                    if q.question_type == 'fill_blank':
                        q_data['blanks'] = [b for b in cfg.get('blanks', []) if str(b).strip()]
                        q_data['blank_count'] = max(len(q_data['blanks']), 1)
                    elif q.question_type == 'matching':
                        q_data['pairs'] = cfg.get('pairs', [])
                        q_data['match_bank'] = sorted(
                            {str(p.get('right', '')).strip() for p in q_data['pairs'] if p.get('right')}
                        )
                    elif q.question_type == 'ordering':
                        q_data['ordering_items'] = sorted(
                            cfg.get('items', []), key=lambda i: i.get('order', 0)
                        )
                    questions.append(q_data)
                entry['questions'] = questions
                entry['max_points'] = sum(q.points for q in
                                          (qd['question'] for qd in questions))
                total_max_points += entry['max_points']
            elif item.item_type == 'exercise' and content_obj:
                entry['exercise'] = content_obj
                entry['exercise_items'] = _normalize_exercise_items(content_obj, include_answers)
                entry['exercise_type'] = content_obj.exercise_type
                entry['exercise_bank'] = sorted(
                    {i['answer'] for i in entry['exercise_items'] if i['is_match'] and i['answer']}
                )
            elif item.item_type == 'video' and content_obj:
                entry['video'] = content_obj
            elif item.item_type == 'material' and content_obj:
                entry['material'] = content_obj
            items.append(entry)
        modules.append({'module': module, 'items': items})

    stats = {'lessons': 0, 'tests': 0, 'exercises': 0, 'videos': 0, 'materials': 0, 'questions': 0}
    for m in modules:
        for entry in m['items']:
            if entry['type'] == 'lesson' and entry['lesson']:
                stats['lessons'] += 1
            elif entry['type'] == 'test' and entry['test']:
                stats['tests'] += 1
                stats['questions'] += len(entry.get('questions', []))
            elif entry['type'] == 'exercise' and entry['exercise']:
                stats['exercises'] += 1
            elif entry['type'] == 'video' and entry['video']:
                stats['videos'] += 1
            elif entry['type'] == 'material':
                stats['materials'] += 1

    if worksheet:
        modules = [m for m in modules if m['items']]

    context = {
        'course': course,
        'modules': modules,
        'include_answers': include_answers,
        'worksheet': worksheet,
        'total_max_points': total_max_points,
        'teacher': request.user,
        'stats': stats,
    }
    return render(request, 'teachers/course_export.html', context)