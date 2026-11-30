"""
ASGI config for hinivet project.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'hinivet.settings')


django_asgi_app = get_asgi_application()

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter

from teachers import routing as teachers_routing
from live_lessons import routing as live_lessons_routing
from chats import routing as chats_routing
from events import routing as events_routing
from boards import routing as boards_routing

websocket_urlpatterns = (
    teachers_routing.websocket_urlpatterns +
    live_lessons_routing.websocket_urlpatterns +
    chats_routing.websocket_urlpatterns +
    events_routing.websocket_urlpatterns +
    boards_routing.websocket_urlpatterns
)

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': AuthMiddlewareStack(
        URLRouter(websocket_urlpatterns)
    ),
})
