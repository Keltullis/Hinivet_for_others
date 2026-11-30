"""teachers/views_sessions.py — управление сессиями (занятиями) внутри модуля.

Сессия группирует несколько элементов модуля в одно «занятие» в стиле Duolingo:
студент открывает один пункт на дорожке курса и проходит все шаги подряд.

Подключается в teachers/urls.py как `views_sessions`.
Безопасность: только владелец курса (@login_required + фильтр по teacher),
изменения только через POST (CSRF-защита Django), лимиты на длину полей.
"""

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from .models import LessonSession, Module, ModuleItem


VALID_ICONS = {value for value, _ in LessonSession.ICON_CHOICES}


def _session_payload(session):
    """JSON-представление сессии для конструктора."""
    return {
        'id': session.pk,
        'title': session.title,
        'description': session.description,
        'icon': session.icon,
        'order': session.order,
        'items_count': session.items.count(),
        'total_xp': session.get_total_xp(),
    }


@login_required
@require_POST
def session_create(request, module_pk):
    """Создать сессию в модуле."""
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)

    title = (request.POST.get('title') or '').strip()
    description = (request.POST.get('description') or '').strip()
    icon = (request.POST.get('icon') or 'star').strip()

    if not title:
        return JsonResponse({'success': False, 'error': 'Укажите название сессии.'}, status=400)
    if len(title) > 200:
        return JsonResponse({'success': False, 'error': 'Название слишком длинное (максимум 200 символов).'}, status=400)
    if len(description) > 300:
        return JsonResponse({'success': False, 'error': 'Описание слишком длинное (максимум 300 символов).'}, status=400)
    if icon not in VALID_ICONS:
        icon = 'star'

    last = module.sessions.order_by('-order').first()
    session = LessonSession.objects.create(
        module=module,
        title=title,
        description=description,
        icon=icon,
        order=(last.order + 1) if last else 0,
    )
    return JsonResponse({'success': True, 'session': _session_payload(session)})


@login_required
@require_POST
def session_update(request, pk):
    """Изменить название/описание/значок сессии."""
    session = get_object_or_404(LessonSession, pk=pk, module__course__teacher=request.user)

    title = (request.POST.get('title') or '').strip()
    description = (request.POST.get('description') or '').strip()
    icon = (request.POST.get('icon') or session.icon).strip()

    if not title:
        return JsonResponse({'success': False, 'error': 'Укажите название сессии.'}, status=400)
    if len(title) > 200 or len(description) > 300:
        return JsonResponse({'success': False, 'error': 'Слишком длинный текст.'}, status=400)
    if icon not in VALID_ICONS:
        icon = session.icon

    session.title = title
    session.description = description
    session.icon = icon
    session.save(update_fields=['title', 'description', 'icon'])
    return JsonResponse({'success': True, 'session': _session_payload(session)})


@login_required
@require_POST
def session_delete(request, pk):
    """Удалить сессию. Элементы НЕ удаляются — они возвращаются в модуль
    как отдельные карточки (session=NULL через on_delete=SET_NULL)."""
    session = get_object_or_404(LessonSession, pk=pk, module__course__teacher=request.user)
    session.delete()
    return JsonResponse({'success': True})


@login_required
@require_POST
def session_assign_item(request, pk):
    """Добавить элемент модуля в сессию (или убрать из неё).

    POST: item_id — элемент; action — 'add' | 'remove'.
    Элемент должен принадлежать тому же модулю, что и сессия.
    """
    session = get_object_or_404(LessonSession, pk=pk, module__course__teacher=request.user)

    try:
        item_id = int(request.POST.get('item_id', ''))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Некорректный элемент.'}, status=400)

    action = request.POST.get('action', 'add')
    item = get_object_or_404(ModuleItem, pk=item_id, module__course__teacher=request.user)

    if item.module_id != session.module_id:
        return JsonResponse({'success': False, 'error': 'Элемент из другого модуля.'}, status=400)

    if action == 'remove':
        if item.session_id == session.pk:
            item.session = None
            item.save(update_fields=['session'])
    else:
        item.session = session
        item.save(update_fields=['session'])

    return JsonResponse({'success': True, 'session': _session_payload(session)})


@login_required
@require_POST
def session_reorder(request, module_pk):
    """Сохранить порядок сессий в модуле. POST: order — id через запятую."""
    module = get_object_or_404(Module, pk=module_pk, course__teacher=request.user)

    raw = (request.POST.get('order') or '').strip()
    try:
        ids = [int(x) for x in raw.split(',') if x.strip()]
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Некорректный порядок.'}, status=400)

    sessions = {s.pk: s for s in module.sessions.all()}
    for position, sid in enumerate(ids):
        session = sessions.get(sid)
        if session is not None and session.order != position:
            session.order = position
            session.save(update_fields=['order'])

    return JsonResponse({'success': True})
