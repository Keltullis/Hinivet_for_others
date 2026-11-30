"""
Часовой пояс пользователя.

Браузер сообщает свою зону через cookie ``hinivet_tz`` (см. скрипт в базовых
шаблонах), middleware активирует её для текущего запроса, и все даты в шаблонах
(``|date``, ``|time``, ``timesince`` и т. д.) отображаются в локальном времени
пользователя, а не в TIME_ZONE проекта.
"""
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

TZ_COOKIE_NAME = 'hinivet_tz'


class UserTimezoneMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # JS кладёт пояс через encodeURIComponent: "Asia/Yekaterinburg"
        # приходит как "Asia%2FYekaterinburg" — декодируем обратно.
        tz_name = unquote(request.COOKIES.get(TZ_COOKIE_NAME, '')).strip()

        activated = False
        if tz_name and len(tz_name) <= 64:
            try:
                zone = ZoneInfo(tz_name)
                timezone.activate(zone)
                activated = True
            except (ZoneInfoNotFoundError, ValueError):
                pass

        try:
            return self.get_response(request)
        finally:
            if activated:
                timezone.deactivate()