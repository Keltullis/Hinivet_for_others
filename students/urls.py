from django.urls import path, include
from . import views
from . import views_notifications
from . import views_sessions

app_name = 'students'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('dashboard/', views.dashboard, name='dashboard_redirect'),
    path('courses/', views.course_catalog, name='course_catalog'),
    path('courses/join/', views.course_join_by_code, name='course_join_by_code'),
    path('courses/<int:pk>/', views.course_detail, name='course_detail'),
    path('courses/<int:pk>/enroll/', views.course_enroll, name='course_enroll'),
    path('courses/<int:pk>/code/', views.course_enter_code, name='course_enter_code'),
    path('courses/<int:pk>/learn/', views.course_learn, name='course_learn'),
    path('my-courses/', views.my_courses, name='my_courses'),
    path('items/<int:pk>/start/', views.item_start, name='item_start'),

    # --- Сессии (занятия в стиле Duolingo) ---
    path('sessions/<int:pk>/start/', views_sessions.session_start, name='session_start'),
    path('sessions/<int:pk>/leave/', views_sessions.session_leave, name='session_leave'),
    path('sessions/<int:pk>/congrats/', views_sessions.session_congrats, name='session_congrats'),
    path('lessons/<int:pk>/', views.lesson_view, name='lesson_view'),
    path('lessons/<int:pk>/complete/', views.lesson_complete, name='lesson_complete'),
    path('exercises/<int:pk>/start/', views.exercise_start, name='exercise_start'),
    path('exercises/<int:pk>/submit/', views.exercise_submit, name='exercise_submit'),
    path('tests/<int:pk>/start/', views.test_start, name='test_start'),
    path('tests/<int:pk>/take/', views.test_take, name='test_take'),
    path('tests/attempt/<int:attempt_pk>/submit/', views.test_submit, name='test_submit'),
    path('tests/attempt/<int:attempt_pk>/results/', views.test_results, name='test_results'),
    path('videos/<int:pk>/watch/', views.video_watch, name='video_watch'),
    path('videos/<int:pk>/progress/', views.video_progress_update, name='video_progress_update'),
    path('materials/<int:pk>/', views.material_view, name='material_view'),
    path('profile/', views.profile, name='profile'),
    path('achievements/', views.achievements, name='achievements'),
    path('achievements/mark-seen/', views.mark_achievement_seen, name='mark_achievement_seen'),
    path('leaderboard/', views.leaderboard, name='leaderboard'),
    path('delete-avatar/', views.delete_avatar, name='delete_avatar'),

    # --- Уведомления (виджет, без отдельной страницы) ---
    path('notifications/feed/', views_notifications.notifications_feed, name='notifications_feed'),
    path('notifications/<int:pk>/read/', views_notifications.mark_notification_read, name='mark_notification_read'),
    path('notifications/mark-all-read/', views_notifications.mark_all_notifications_read, name='mark_all_notifications_read'),
    path('notifications/<int:pk>/delete/', views_notifications.delete_notification, name='delete_notification'),
    path('notifications/delete-all/', views_notifications.delete_all_notifications, name='delete_all_notifications'),

    path('materials/', views.materials_list, name='materials'),
    path('materials/category/<slug:slug>/', views.material_category_detail, name='material_category_detail'),
    path('materials/<int:pk>/download/', views.material_download, name='material_download'),
    path('materials/<int:pk>/download-complete/', views.material_download_and_complete, name='material_download_and_complete'),
    
 
    path('vocabulary/', include('vocabulary.urls')),
    path('complete-onboarding/', views.complete_onboarding, name='complete_onboarding'),

    path('speaking/<int:pk>/upload/', views.speaking_upload_audio, name='speaking_upload_audio'),
    path('speaking/<int:pk>/submit/', views.speaking_submit, name='speaking_submit'),

    path('profile/<int:user_id>/', views.profile_detail, name='profile_detail'),

    # --- Безопасность тестов (анти-чит) ---
    path('security/report/', views.security_report, name='security_report'),
]
