from django.urls import path
from . import views

app_name = 'moderator'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    # Пользователи
    path('users/', views.users_list, name='users'),
    path('users/<int:pk>/', views.user_detail, name='user_detail'),
    path('users/<int:pk>/toggle-active/', views.user_toggle_active, name='user_toggle_active'),
    path('users/<int:pk>/update/', views.user_update, name='user_update'),
    path('users/<int:pk>/reset-password/', views.user_reset_password, name='user_reset_password'),
    path('users/<int:pk>/delete/', views.user_delete, name='user_delete'),

    # Контроль преподавателей
    path('teachers/', views.teachers_list, name='teachers'),
    path('teachers/<int:pk>/', views.teacher_detail, name='teacher_detail'),
    path('teachers/<int:pk>/lesson/<int:lesson_id>/', views.teacher_lesson_detail, name='teacher_lesson'),
    path('teachers/<int:pk>/lesson/<int:lesson_id>/export/', views.teacher_lesson_export, name='teacher_lesson_export'),

    # Уведомления
    path('notifications/', views.notifications_page, name='notifications'),
    path('notifications/send/', views.notifications_send, name='notifications_send'),
    path('notifications/user-search/', views.notifications_user_search, name='notifications_user_search'),

    # Контент
    path('content/', views.content_overview, name='content'),
    path('content/course/<int:pk>/toggle-published/', views.course_toggle_published, name='course_toggle_published'),

    # Мониторинг
    path('activity/', views.activity_monitor, name='activity'),
    path('tests/', views.tests_monitor, name='tests'),
    path('security/', views.security_monitor, name='security'),
    path('security/violation/<int:pk>/clear/', views.violation_clear, name='violation_clear'),
    path('security/violations/export/', views.violations_export, name='violations_export'),
    path('security/violations/clear-user/<int:user_id>/', views.violations_clear_user, name='violations_clear_user'),
    path('feedback/', views.feedback_monitor, name='feedback'),
    path('feedback/<int:pk>/toggle-resolved/', views.feedback_toggle_resolved, name='feedback_toggle_resolved'),

    # Журнал аудита
    path('logs/', views.logs_page, name='logs'),

    # Тех. поддержка
    path('support/', views.support_inbox, name='support'),
    path('support/avatar/', views.support_avatar, name='support_avatar'),
    path('support/<int:room_id>/', views.support_room, name='support_room'),
]
