"""Middleware: показывает все даты в часовом поясе посетителя.

Браузер определяет свой часовой пояс через JS (Intl API) и сохраняет его
в cookie `user_tz`. Этот middleware читает cookie, валидирует название пояса
и активирует его для текущего запроса — после этого Django автоматически
конвертирует все даты в шаблонах ({{ ...|date }}) в локальное время зрителя.

Работает для ВСЕГО сайта (не только модераторки): где бы ни находился
пользователь — Мальдивы, Китай, Москва — время он видит своё.

Подключение в settings.py (после SessionMiddleware):

    MIDDLEWARE = [
        ...
        'django.contrib.sessions.middleware.SessionMiddleware',
        'moderator.middleware.TimezoneMiddleware',
        ...
    ]
"""

import zoneinfo
from urllib.parse import unquote

from django.utils import timezone


class TimezoneMiddleware:
    """Активирует часовой пояс из cookie `user_tz` на время запроса."""

    COOKIE_NAME = 'user_tz'
    # Защита от мусора в cookie: максимум 64 символа, только допустимые знаки.
    MAX_LEN = 64

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tzname = request.COOKIES.get(self.COOKIE_NAME, '')
        # JS кладёт пояс через encodeURIComponent: "Asia/Yekaterinburg"
        # приходит как "Asia%2FYekaterinburg" — декодируем обратно.
        tzname = unquote(tzname)

        # Декодированный активный пояс — для показа в шаблонах
        # (например, индикатор в сайдбаре модераторки: {{ request.user_tz }}).
        request.user_tz = None

        if tzname and len(tzname) <= self.MAX_LEN:
            try:
                # zoneinfo принимает только реальные названия IANA
                # ("Asia/Shanghai", "Indian/Maldives", "Europe/Moscow"...),
                # на любой мусор бросит исключение — активации не будет.
                timezone.activate(zoneinfo.ZoneInfo(tzname))
                request.user_tz = tzname
            except (zoneinfo.ZoneInfoNotFoundError, ValueError, KeyError):
                timezone.deactivate()
        else:
            # Нет cookie — остаётся TIME_ZONE из settings.py.
            timezone.deactivate()

        response = self.get_response(request)
        timezone.deactivate()
        return response
