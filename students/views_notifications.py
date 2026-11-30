"""students/views_notifications.py — самостоятельный модуль view-функций
виджета уведомлений. Подключается в urls.py через
`from . import views_notifications`. Ваш основной views.py менять НЕ нужно:
старые функции notifications / load_more_notifications / mark_* / delete_*
там просто становятся мёртвым кодом, их можно удалить в любой момент.
"""
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.timesince import timesince
from django.views.decorators.http import require_GET, require_POST

from .models import Notification


def _unread_count(user):
    return Notification.objects.filter(user=user, is_read=False).count()


def _serialize_notification(n):
    return {
        'id': n.pk,
        'title': n.title,
        'message': n.message,
        'type': n.notification_type,
        'is_read': n.is_read,
        'link': n.link,
        'time_ago': f'{timesince(n.created_at)} назад',
    }


@login_required
@require_GET
def notifications_feed(request):
    """JSON-лента для виджета уведомлений (с пагинацией и фильтром)."""
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    only_unread = request.GET.get('filter') == 'unread'

    qs = Notification.objects.filter(user=request.user)
    if only_unread:
        qs = qs.filter(is_read=False)

    paginator = Paginator(qs.order_by('-created_at'), 10)
    if page > paginator.num_pages:
        items = []
        has_next = False
    else:
        page_obj = paginator.page(page)
        items = [_serialize_notification(n) for n in page_obj]
        has_next = page_obj.has_next()

    return JsonResponse({
        'notifications': items,
        'has_next': has_next,
        'unread_count': _unread_count(request.user),
    })


@login_required
@require_POST
def mark_notification_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])
    return JsonResponse({'success': True, 'unread_count': _unread_count(request.user)})


@login_required
@require_POST
def mark_all_notifications_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'success': True, 'unread_count': 0})


@login_required
@require_POST
def delete_notification(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    notification.delete()
    return JsonResponse({'success': True, 'unread_count': _unread_count(request.user)})


@login_required
@require_POST
def delete_all_notifications(request):
    deleted, _ = Notification.objects.filter(user=request.user).delete()
    return JsonResponse({'success': True, 'deleted_count': deleted, 'unread_count': 0})
