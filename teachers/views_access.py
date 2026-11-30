"""teachers/views_access.py — управление порядком открытия заданий.

Подключается в teachers/urls.py как `views_access`.
Безопасность: только владелец курса (@login_required + фильтр по teacher),
изменения только через POST (CSRF-защита Django).
"""

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from .models import Course, ModuleItem


VALID_UNLOCK_MODES = {value for value, _ in Course.UNLOCK_MODE_CHOICES}


@login_required
@require_POST
def set_unlock_mode(request, pk):
    """Сменить режим открытия заданий курса (из конструктора, без перезагрузки)."""
    course = get_object_or_404(Course, pk=pk, teacher=request.user)
    mode = request.POST.get('unlock_mode', '')
    if mode not in VALID_UNLOCK_MODES:
        return JsonResponse({'success': False, 'error': 'Неизвестный режим'}, status=400)
    course.unlock_mode = mode
    course.save(update_fields=['unlock_mode'])
    return JsonResponse({
        'success': True,
        'unlock_mode': course.unlock_mode,
        'label': course.get_unlock_mode_display(),
    })


@login_required
@require_POST
def toggle_item_open(request, pk):
    """Переключить флаг «всегда открыт» у элемента модуля."""
    item = get_object_or_404(
        ModuleItem, pk=pk, module__course__teacher=request.user
    )
    item.is_always_open = not item.is_always_open
    item.save(update_fields=['is_always_open'])
    return JsonResponse({'success': True, 'is_always_open': item.is_always_open})
