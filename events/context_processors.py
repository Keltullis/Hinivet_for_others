"""Контекст-процессор косметики: активная рамка аватара и баннер профиля.

Подключение в settings.py → TEMPLATES → OPTIONS → context_processors:
    'events.context_processors.active_cosmetics',
"""

from .models import UserCosmetic, COSMETIC_FRAMES, COSMETIC_BANNERS


def active_cosmetics(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {}
    # Выполняется на каждом запросе — тянем только 2 колонки, без ORM-объектов
    active = UserCosmetic.objects.filter(
        user=request.user, is_active=True,
    ).values_list('kind', 'code')
    frame_css = ''
    banner_css = ''
    for kind, code in active:
        if kind == UserCosmetic.KIND_FRAME:
            frame_css = COSMETIC_FRAMES.get(code, {}).get('css', '')
        elif kind == UserCosmetic.KIND_BANNER:
            banner_css = COSMETIC_BANNERS.get(code, {}).get('css', '')
    return {
        'active_frame_css': frame_css,
        'active_banner_css': banner_css,
    }
