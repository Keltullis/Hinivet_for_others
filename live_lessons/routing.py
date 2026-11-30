from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(
        r"ws/live-lesson/(?P<room_code>[0-9a-f-]+)/$",
        consumers.LiveLessonConsumer.as_asgi(),
    ),
]
