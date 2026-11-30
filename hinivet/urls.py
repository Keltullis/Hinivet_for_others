from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import TemplateView
from django.http import FileResponse


def favicon(request):
    return FileResponse(
        open(settings.BASE_DIR / 'main' / 'static' / 'img' / 'favicon.ico', 'rb'),
        content_type='image/x-icon',
    )


urlpatterns = [
    path('dfWp4MG25kk/', admin.site.urls),
    path('favicon.ico', favicon),

    path('terms/', TemplateView.as_view(template_name='legal/terms.html'), name='terms'),
    path('privacy/', TemplateView.as_view(template_name='legal/privacy.html'), name='privacy'),

    path('', include('main.urls', namespace='main')),
    path('users/', include('users.urls', namespace='users')),
    path('socialmedia/', include('socialmedia.urls')),
    path('teacher/', include('teachers.urls')),
    path('students/', include('students.urls')),
    path('vocabulary/', include('vocabulary.urls')),
    path('public/', include('public.urls')),
    path('teacher/', include('private_courses.urls')),
    path("live/", include("live_lessons.urls", namespace="live_lessons")),
    path("feedback/", include("feedback.urls")),
    path('chats/', include('chats.urls', namespace='chats')),
    path('moderator/', include('moderator.urls')),
    path('events/', include('events.urls')),
    path('search/', include('sitesearch.urls', namespace='sitesearch')),
    path('schedule/', include('schedule.urls', namespace='schedule')),
    path('boards/', include('boards.urls', namespace='boards')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    if settings.STATICFILES_DIRS:
        urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])