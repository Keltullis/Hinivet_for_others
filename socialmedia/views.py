"""
Представления приложения «Рилсы».

Обработка видео (сжатие, обрезка, обложка) вынесена в processing.py
и выполняется в фоновом потоке — пользователь не ждёт ffmpeg.
В ленте и галерее показываются только полностью обработанные рилсы.
"""

import json
import logging
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST

from .models import (
    MAX_COMMENTS_PER_USER_PER_REEL,
    Reel,
    ReelComment,
    ReelCommentLike,
    ReelLike,
    ReelView,
)
from .processing import max_duration, schedule_processing

logger = logging.getLogger('socialmedia.reels')

# Максимальный размер исходного файла (до сжатия), байт.
MAX_UPLOAD_SIZE = int(getattr(settings, 'REELS_MAX_UPLOAD_SIZE', 200 * 1024 * 1024))

ALLOWED_EXTENSIONS = {'mp4', 'mov', 'webm', 'm4v', 'avi', 'mkv'}


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def is_editor(user):
    """Может ли пользователь публиковать рилсы."""
    if not user.is_authenticated:
        return False
    return getattr(user, 'is_editor', False) or user.is_staff


def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def user_display(user):
    """Сериализация пользователя для UI: имя, аватар, инициалы."""
    full_name = (user.get_full_name() or '').strip() or user.username

    avatar_url = None
    avatar = getattr(user, 'avatar', None)
    if avatar:
        try:
            avatar_url = avatar.url
        except ValueError:
            avatar_url = None

    first = (getattr(user, 'first_name', '') or '').strip()
    last = (getattr(user, 'last_name', '') or '').strip()
    initials = (first[:1] + last[:1]).upper() if (first or last) else user.username[:2].upper()

    return {
        'id': user.id,
        'name': full_name,
        'avatar': avatar_url,
        'initials': initials,
    }


def serialize_comment(comment, request_user):
    user_liked = False
    if request_user.is_authenticated:
        user_liked = comment.likes.filter(user=request_user).exists()
    return {
        'id': str(comment.id),
        'text': comment.text,
        'user': user_display(comment.user),
        'likes_count': comment.likes_count,
        'user_liked': user_liked,
        'parent_id': str(comment.parent_id) if comment.parent_id else None,
        'can_delete': request_user.is_authenticated
        and (comment.user_id == request_user.id or request_user.is_staff),
        'created_at': comment.created_at.isoformat(),
    }


def serialize_reel(reel, request_user, liked_ids=None):
    """Сериализация рилса для API ленты (бесконечная прокрутка)."""
    if liked_ids is not None:
        user_liked = reel.id in liked_ids
    elif request_user.is_authenticated:
        user_liked = ReelLike.objects.filter(user=request_user, reel=reel).exists()
    else:
        user_liked = False

    thumbnail_url = None
    if reel.thumbnail:
        try:
            thumbnail_url = reel.thumbnail.url
        except ValueError:
            thumbnail_url = None

    return {
        'id': str(reel.id),
        'video_url': reel.playback_url,
        'thumbnail_url': thumbnail_url,
        'description': reel.description,
        'author': user_display(reel.author),
        'likes_count': reel.likes_count,
        'comments_count': reel.comments_count,
        'views_count': reel.views_count,
        'user_liked': user_liked,
        'can_delete': request_user.is_authenticated
        and (reel.author_id == request_user.id or request_user.is_staff),
        'detail_url': reverse('socialmedia:reel_detail', kwargs={'reel_id': reel.id}),
        'created_at': reel.created_at.isoformat(),
    }


def published_reels():
    """Только опубликованные И обработанные рилсы."""
    return (
        Reel.objects.filter(is_published=True, is_processed=True)
        .select_related('author')
    )


def _processing_failed(reel):
    data = reel.overlay_data if isinstance(reel.overlay_data, dict) else {}
    return bool(data.get('processing_failed'))


# ---------------------------------------------------------------------------
# Страницы
# ---------------------------------------------------------------------------
def reels_gallery(request):
    """Галерея всех рилсов (сетка)."""
    reels = published_reels()

    paginator = Paginator(reels, 12)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    # Рилсы автора, которые ещё обрабатываются, — показываем плашку.
    my_processing = []
    if request.user.is_authenticated:
        my_processing = list(
            Reel.objects.filter(
                author=request.user, is_processed=False
            ).order_by('-created_at')[:4]
        )

    context = {
        'reels': page_obj,
        'is_editor': is_editor(request.user),
        'my_processing': my_processing,
    }
    return render(request, 'socialmedia/reels_gallery.html', context)


def reels_feed(request):
    """Вертикальная лента рилсов."""
    reels = published_reels()

    start_id = request.GET.get('start')
    start_reel = None
    if start_id:
        try:
            start_reel = Reel.objects.get(id=start_id, is_published=True, is_processed=True)
            reels = reels.filter(created_at__lte=start_reel.created_at)
        except Exception:
            # Невалидный UUID или несуществующий рилс — просто открываем ленту сначала.
            start_reel = None

    paginator = Paginator(reels, 5)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    liked_ids = set()
    if request.user.is_authenticated:
        liked_ids = set(
            ReelLike.objects.filter(
                user=request.user,
                reel__in=[r.id for r in page_obj],
            ).values_list('reel_id', flat=True)
        )

    for reel in page_obj:
        reel.user_liked = reel.id in liked_ids
        reel.can_delete = request.user.is_authenticated and (
            reel.author_id == request.user.id or request.user.is_staff
        )

    context = {
        'reels': page_obj,
        'is_editor': is_editor(request.user),
        'max_comments': MAX_COMMENTS_PER_USER_PER_REEL,
        'feed_before': (
            start_reel.created_at.isoformat() if start_reel else ''
        ),
    }
    return render(request, 'socialmedia/reels_feed.html', context)


def reel_detail(request, reel_id):
    """Страница одного рилса."""
    reel = get_object_or_404(Reel.objects.select_related('author'), id=reel_id)

    is_owner = request.user.is_authenticated and (
        reel.author_id == request.user.id or request.user.is_staff
    )

    # Необработанные / неопубликованные рилсы видит только автор и персонал.
    if (not reel.is_processed or not reel.is_published) and not is_owner:
        raise Http404

    # Рилс ещё обрабатывается — показываем экран ожидания без счёта просмотров.
    if not reel.is_processed:
        context = {
            'reel': reel,
            'processing': True,
            'processing_failed': _processing_failed(reel),
            'status_url': reverse(
                'socialmedia:reel_status', kwargs={'reel_id': reel.id}
            ),
        }
        return render(request, 'socialmedia/reel_detail.html', context)

    # --- Учёт просмотров -------------------------------------------------
    if request.user.is_authenticated:
        recent_view = (
            ReelView.objects.filter(user=request.user, reel=reel)
            .order_by('-created_at')
            .first()
        )
        if not recent_view:
            ReelView.objects.create(user=request.user, reel=reel)
            reel.increment_views()
    else:
        if not request.session.session_key:
            request.session.save()
        session_key = request.session.session_key
        ip_address = get_client_ip(request)
        recent_view = (
            ReelView.objects.filter(
                session_key=session_key, ip_address=ip_address, reel=reel
            )
            .order_by('-created_at')
            .first()
        )
        if not recent_view:
            ReelView.objects.create(
                reel=reel, session_key=session_key, ip_address=ip_address
            )
            reel.increment_views()

    user_liked = False
    if request.user.is_authenticated:
        user_liked = ReelLike.objects.filter(user=request.user, reel=reel).exists()

    comments = (
        reel.comments.filter(is_active=True, parent__isnull=True)
        .select_related('user')
        .prefetch_related('replies__user')
    )

    context = {
        'reel': reel,
        'processing': False,
        'user_liked': user_liked,
        'comments': comments,
        'is_owner': is_owner,
        'is_editor': is_editor(request.user),
        'max_comments': MAX_COMMENTS_PER_USER_PER_REEL,
        'remaining_comments': reel.user_remaining_comments(request.user),
    }
    return render(request, 'socialmedia/reel_detail.html', context)


@login_required
def create_reel(request):
    """Студия создания рилса: загрузка, обрезка, обложка, описание."""
    if not is_editor(request.user):
        return redirect('socialmedia:reels_gallery')

    if request.method == 'POST':
        return handle_reel_upload(request)

    context = {
        'max_upload_mb': MAX_UPLOAD_SIZE // (1024 * 1024),
        'max_duration': int(max_duration()),
    }
    return render(request, 'socialmedia/create_reel.html', context)


# ---------------------------------------------------------------------------
# Загрузка
# ---------------------------------------------------------------------------
def handle_reel_upload(request):
    """Принять видео + параметры монтажа, поставить обработку в фон."""
    if not is_editor(request.user):
        return JsonResponse({'success': False, 'error': 'Недостаточно прав'}, status=403)

    video_file = request.FILES.get('video')
    if not video_file:
        return JsonResponse({'success': False, 'error': 'Видео не выбрано'}, status=400)

    ext = os.path.splitext(video_file.name)[1].lstrip('.').lower()
    content_type = (video_file.content_type or '').lower()
    if ext not in ALLOWED_EXTENSIONS or not content_type.startswith('video/'):
        return JsonResponse(
            {'success': False, 'error': 'Неподдерживаемый формат видео. Загрузите MP4, MOV или WebM.'},
            status=400,
        )

    if video_file.size > MAX_UPLOAD_SIZE:
        return JsonResponse(
            {
                'success': False,
                'error': 'Файл слишком большой (максимум %d МБ).' % (MAX_UPLOAD_SIZE // (1024 * 1024)),
            },
            status=400,
        )

    description = (request.POST.get('description') or '').strip()[:2200]

    # --- Параметры монтажа из редактора -------------------------------
    speed = _post_float(request, 'speed', 1.0)
    if speed not in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
        speed = 1.0

    rotate = request.POST.get('rotate') or '0'
    if rotate not in ('0', '90', '180', '270'):
        rotate = '0'

    volume = _post_float(request, 'volume', 1.0)
    volume = max(0.0, min(volume, 2.0))

    filters = {
        'preset': (request.POST.get('filter_preset') or 'none')[:20],
        'brightness': max(-0.5, min(_post_float(request, 'f_brightness', 0.0), 0.5)),
        'contrast': max(0.5, min(_post_float(request, 'f_contrast', 1.0), 1.6)),
        'saturation': max(0.0, min(_post_float(request, 'f_saturation', 1.0), 2.0)),
    }

    edit_options = {
        'trim_start': _post_float(request, 'trim_start', 0.0),
        'trim_end': _post_float(request, 'trim_end', 0.0),
        'cover_time': _post_float(request, 'cover_time', 0.0),
        'mute_audio': request.POST.get('mute_audio') == '1',
        'speed': speed,
        'rotate': rotate,
        'flip_h': request.POST.get('flip_h') == '1',
        'volume': volume,
        'filters': filters,
    }

    # --- Слои-наложения (текст и стикеры, отрисованные в PNG) ----------
    overlay_files = request.FILES.getlist('overlays')
    overlays_meta = []
    try:
        overlays_meta = json.loads(request.POST.get('overlays_meta') or '[]')
        if not isinstance(overlays_meta, list):
            overlays_meta = []
    except (json.JSONDecodeError, TypeError):
        overlays_meta = []

    if len(overlay_files) > 12:
        return JsonResponse(
            {'success': False, 'error': 'Слишком много слоёв (максимум 12).'}, status=400
        )
    for f in overlay_files:
        if f.size > 8 * 1024 * 1024:
            return JsonResponse(
                {'success': False, 'error': 'Слой-наложение слишком большой.'}, status=400
            )
        if not (f.content_type or '').startswith('image/'):
            return JsonResponse(
                {'success': False, 'error': 'Слои должны быть изображениями.'}, status=400
            )

    reel = Reel.objects.create(
        author=request.user,
        video=video_file,
        description=description,
        overlay_data=edit_options,
        is_published=True,
        is_processed=False,
    )

    # Сохраняем слои: PNG уже полнокадровые (позиция «запечена» на клиенте),
    # серверу остаётся наложить их в нужном интервале времени.
    from .models import ReelOverlayImage
    for i, f in enumerate(overlay_files):
        meta = overlays_meta[i] if i < len(overlays_meta) and isinstance(overlays_meta[i], dict) else {}
        ReelOverlayImage.objects.create(
            reel=reel,
            image=f,
            start_time=max(0.0, _to_safe_float(meta.get('start'), 0.0)),
            end_time=_to_safe_float(meta.get('end'), None),
            z_index=i + 1,
        )

    # Фоновая обработка стартует после фиксации транзакции.
    transaction.on_commit(lambda: schedule_processing(reel.id))

    logger.info('Рилс %s загружен пользователем %s, обработка запущена', reel.id, request.user.id)

    return JsonResponse({
        'success': True,
        'reel_id': str(reel.id),
        'redirect_url': reverse('socialmedia:reel_detail', kwargs={'reel_id': reel.id}),
        'status_url': reverse('socialmedia:reel_status', kwargs={'reel_id': reel.id}),
    })


def _to_safe_float(value, default=None):
    try:
        if value is None or value == '':
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _post_float(request, key, default=0.0):
    try:
        value = request.POST.get(key)
        if value in (None, ''):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


@require_GET
def reel_status(request, reel_id):
    """Статус фоновой обработки (для опроса со страницы рилса)."""
    reel = get_object_or_404(Reel, id=reel_id)
    return JsonResponse({
        'processed': reel.is_processed,
        'failed': _processing_failed(reel),
    })


# ---------------------------------------------------------------------------
# Действия с рилсом
# ---------------------------------------------------------------------------
@login_required
@require_POST
def toggle_like(request, reel_id):
    reel = get_object_or_404(Reel, id=reel_id)
    like, created = ReelLike.objects.get_or_create(user=request.user, reel=reel)
    if not created:
        like.delete()
        liked = False
    else:
        liked = True
    reel.update_likes_count()
    return JsonResponse({'liked': liked, 'likes_count': reel.likes_count})


@login_required
@require_POST
def add_comment(request, reel_id):
    """Комментарий или ответ (лимит 5 сообщений на пользователя)."""
    reel = get_object_or_404(Reel, id=reel_id)

    text = (request.POST.get('text') or '').strip()
    if not text:
        return JsonResponse({'error': 'Введите текст комментария'}, status=400)
    if len(text) > 1000:
        return JsonResponse({'error': 'Комментарий слишком длинный'}, status=400)

    if not reel.user_can_comment(request.user):
        return JsonResponse({
            'error': 'Достигнут лимит %d сообщений под этим видео.' % MAX_COMMENTS_PER_USER_PER_REEL,
            'limit_reached': True,
        }, status=403)

    parent = None
    parent_id = request.POST.get('parent_id')
    if parent_id:
        parent = get_object_or_404(ReelComment, id=parent_id, reel=reel)
        # Ответы держим в один уровень: ответ на ответ цепляется к корню.
        if parent.parent_id:
            parent = parent.parent

    comment = ReelComment.objects.create(
        user=request.user, reel=reel, parent=parent, text=text
    )
    reel.update_comments_count()

    return JsonResponse({
        'success': True,
        'comment': serialize_comment(comment, request.user),
        'comments_count': reel.comments_count,
        'remaining_comments': reel.user_remaining_comments(request.user),
    })


@login_required
@require_POST
def delete_comment(request, comment_id):
    comment = get_object_or_404(ReelComment, id=comment_id)
    if comment.user_id != request.user.id and not request.user.is_staff:
        return JsonResponse({'error': 'Недостаточно прав'}, status=403)

    reel = comment.reel
    comment.is_active = False
    comment.save(update_fields=['is_active'])
    # Скрываем и ответы на удалённый комментарий.
    comment.replies.update(is_active=False)
    reel.update_comments_count()

    return JsonResponse({
        'success': True,
        'comments_count': reel.comments_count,
        'remaining_comments': reel.user_remaining_comments(request.user),
    })


@login_required
@require_POST
def toggle_comment_like(request, comment_id):
    comment = get_object_or_404(ReelComment, id=comment_id)
    like, created = ReelCommentLike.objects.get_or_create(
        user=request.user, comment=comment
    )
    if not created:
        like.delete()
        liked = False
    else:
        liked = True
    comment.likes_count = comment.likes.count()
    comment.save(update_fields=['likes_count'])
    return JsonResponse({'liked': liked, 'likes_count': comment.likes_count})


@login_required
@require_POST
def delete_reel(request, reel_id):
    """Удалить рилс вместе с файлами (файлы чистятся сигналами моделей)."""
    reel = get_object_or_404(Reel, id=reel_id)
    if reel.author_id != request.user.id and not request.user.is_staff:
        return JsonResponse({'error': 'Недостаточно прав'}, status=403)
    reel.delete()
    return JsonResponse({
        'success': True,
        'redirect_url': reverse('socialmedia:reels_gallery'),
    })


@require_POST
def record_view_time(request, reel_id):
    """Сохранить длительность просмотра (аналитика)."""
    reel = get_object_or_404(Reel, id=reel_id)

    # Принимаем и form-urlencoded (sendBeacon/URLSearchParams из ленты),
    # и JSON — раньше форма из ленты падала с 400.
    duration = None
    raw = request.POST.get('duration')
    if raw is None:
        content_type = (request.content_type or '').lower()
        if 'json' in content_type or (request.body or b'').lstrip()[:1] == b'{':
            try:
                raw = json.loads(request.body).get('duration')
            except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
                raw = None
        else:
            try:
                from urllib.parse import parse_qs
                raw = (parse_qs(request.body.decode('utf-8')).get('duration') or [None])[0]
            except Exception:
                raw = None
    try:
        duration = float(raw)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Некорректные данные'}, status=400)

    duration = max(0.0, min(duration, 86400.0))

    if request.user.is_authenticated:
        view = (
            ReelView.objects.filter(user=request.user, reel=reel)
            .order_by('-created_at')
            .first()
        )
    else:
        session_key = request.session.session_key
        ip_address = get_client_ip(request)
        view = (
            ReelView.objects.filter(
                session_key=session_key, ip_address=ip_address, reel=reel
            )
            .order_by('-created_at')
            .first()
        )

    if view:
        view.watch_duration = max(view.watch_duration, duration)
        view.save(update_fields=['watch_duration'])

    return JsonResponse({'success': True})


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@require_GET
def api_reels_list(request):
    """Порция рилсов для бесконечной прокрутки ленты."""
    reels = published_reels()

    # Курсор ленты, открытой «с середины» (?start=<id> на странице ленты).
    before = request.GET.get('before')
    if before:
        before_dt = parse_datetime(before)
        if before_dt:
            reels = reels.filter(created_at__lte=before_dt)

    paginator = Paginator(reels, 5)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    liked_ids = set()
    if request.user.is_authenticated:
        liked_ids = set(
            ReelLike.objects.filter(
                user=request.user, reel__in=[r.id for r in page_obj]
            ).values_list('reel_id', flat=True)
        )

    return JsonResponse({
        'reels': [serialize_reel(r, request.user, liked_ids) for r in page_obj],
        'has_next': page_obj.has_next(),
        'next_page': page_obj.next_page_number() if page_obj.has_next() else None,
    })


@require_GET
def api_reel_comments(request, reel_id):
    """Все активные комментарии рилса, с ответами."""
    reel = get_object_or_404(Reel, id=reel_id)
    roots = (
        reel.comments.filter(is_active=True, parent__isnull=True)
        .select_related('user')
        .prefetch_related('replies__user')
    )

    data = []
    for root in roots:
        item = serialize_comment(root, request.user)
        item['replies'] = [
            serialize_comment(r, request.user)
            for r in root.replies.filter(is_active=True)
        ]
        data.append(item)

    return JsonResponse({
        'comments': data,
        'comments_count': reel.comments_count,
        'remaining_comments': reel.user_remaining_comments(request.user),
        'max_comments': MAX_COMMENTS_PER_USER_PER_REEL,
        'can_comment': request.user.is_authenticated
        and reel.user_can_comment(request.user),
    })
