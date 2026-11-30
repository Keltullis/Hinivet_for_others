from django.urls import path
from . import views
from . import views_library
from . import views_access
from . import views_sessions

app_name = 'teachers'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    path('courses/', views.course_list, name='course_list'),
    path('courses/create/', views.course_create, name='course_create'),
    path('courses/<int:pk>/edit/', views.course_edit, name='course_edit'),
    path('courses/<int:pk>/delete/', views.course_delete, name='course_delete'),
    path('courses/<int:pk>/builder/', views.course_builder, name='course_builder'),
    path('courses/<int:pk>/preview/', views.course_preview, name='course_preview'),
    path('courses/<int:pk>/publish/', views.course_publish, name='course_publish'),

    path('progress/', views.course_progress_select, name='course_progress_select'),
    path('progress/<int:pk>/', views.course_progress_detail, name='course_progress_detail'),
    path('progress/<int:course_id>/student/<int:student_id>/', views.student_detail, name='student_detail'),

    path('api/progress/<int:pk>/data/', views.api_course_progress_data, name='api_course_progress_data'),
    path('api/progress/<int:pk>/stats/', views.api_course_stats, name='api_course_stats'),
    path('api/progress/<int:pk>/activity/', views.api_record_activity, name='api_record_activity'),

    path('export/progress/', views.export_student_progress, name='export_progress'),

    path('modules/', views.module_list, name='module_list'),
    path('modules/create/', views.module_create, name='module_create'),
    path('modules/<int:pk>/', views.module_detail, name='module_detail'),
    path('modules/<int:pk>/edit/', views.module_edit, name='module_edit'),
    path('modules/<int:pk>/delete/', views.module_delete, name='module_delete'),
    path('courses/<int:course_pk>/modules/create/', views.module_create_for_course, name='module_create_for_course'),

    path('module-item/<int:pk>/edit/', views.module_item_edit, name='module_item_edit'),
    path('module-item/<int:pk>/delete/', views.delete_module_item, name='delete_module_item'),

    path('courses/<int:pk>/unlock-mode/', views_access.set_unlock_mode, name='set_unlock_mode'),
    path('module-item/<int:pk>/toggle-open/', views_access.toggle_item_open, name='toggle_item_open'),

    path('modules/<int:module_pk>/sessions/create/', views_sessions.session_create, name='session_create'),
    path('modules/<int:module_pk>/sessions/reorder/', views_sessions.session_reorder, name='session_reorder'),
    path('sessions/<int:pk>/update/', views_sessions.session_update, name='session_update'),
    path('sessions/<int:pk>/delete/', views_sessions.session_delete, name='session_delete'),
    path('sessions/<int:pk>/assign-item/', views_sessions.session_assign_item, name='session_assign_item'),

    path('lessons/', views.lesson_list, name='lesson_list'),
    path('lessons/create/', views.lesson_create, name='lesson_create'),
    path('lessons/<int:pk>/', views.lesson_detail, name='lesson_detail'),
    path('lessons/<int:pk>/edit/', views.lesson_edit, name='lesson_edit'),
    path('lessons/<int:pk>/delete/', views.lesson_delete, name='lesson_delete'),

    path('exercises/', views.exercise_list, name='exercise_list'),
    path('exercises/type-select/', views.exercise_type_select, name='exercise_type_select'),
    path('exercises/create/<str:exercise_type>/', views.exercise_create, name='exercise_create'),
    path('exercises/<int:pk>/', views.exercise_detail, name='exercise_detail'),
    path('exercises/<int:pk>/edit/', views.exercise_edit, name='exercise_edit'),
    path('exercises/<int:pk>/delete/', views.exercise_delete, name='exercise_delete'),

    path('tests/', views.test_list, name='test_list'),
    path('tests/create/', views.test_create, name='test_create'),
    path('tests/<int:pk>/', views.test_detail, name='test_detail'),
    path('tests/<int:pk>/edit/', views.test_edit, name='test_edit'),
    path('tests/<int:pk>/delete/', views.test_delete, name='test_delete'),
    path('tests/<int:pk>/questions/', views.test_questions, name='test_questions'),

    path('tests/<int:test_pk>/questions/create/', views.question_create, name='question_create'),
    path('questions/<int:pk>/edit/', views.question_edit, name='question_edit'),
    path('questions/<int:pk>/delete/', views.question_delete, name='question_delete'),

    path('videos/', views.video_list, name='video_list'),
    path('videos/create/', views.video_create, name='video_create'),
    path('videos/<int:pk>/edit/', views.video_edit, name='video_edit'),
    path('videos/<int:pk>/delete/', views.video_delete, name='video_delete'),
    path('videos/upload-ajax/', views.video_upload_ajax, name='video_upload_ajax'),
    path('videos/<int:pk>/status/', views.check_video_status, name='check_video_status'),
    path('videos/<int:pk>/subtitles/', views.video_subtitles_edit, name='video_subtitles_edit'),
    path('videos/<int:pk>/subtitles/regenerate/', views.video_subtitles_regenerate, name='video_subtitles_regenerate'),

    path('materials/', views.material_categories, name='material_list'),
    path('materials/category/<slug:slug>/', views.material_category_detail, name='material_category_detail'),
    path('materials/upload/', views.material_upload, name='material_upload'),
    path('materials/select/<int:module_pk>/', views.material_select_for_module, name='material_select_for_module'),
    path('materials/add-to-module/', views.material_add_to_module, name='material_add_to_module'),
    path('materials/<int:pk>/edit/', views.material_edit, name='material_edit'),
    path('materials/<int:pk>/delete/', views.material_delete, name='material_delete'),
    path('materials/<int:pk>/download/', views.material_download, name='material_download'),

    path('analytics/', views.analytics, name='analytics'),
    path('student-progress/', views.student_progress, name='student_progress'),

    # ===== Уведомления =====
    path('notifications/', views.notifications, name='notifications'),
    path('notifications/<int:pk>/read/', views.notification_mark_read, name='notification_mark_read'),
    path('notifications/<int:pk>/delete/', views.notification_delete, name='notification_delete'),
    path('notifications/delete-all/', views.notifications_delete_all, name='notifications_delete_all'),
    path('notifications/mark-all-read/', views.notifications_mark_all_read, name='notifications_mark_all_read'),

    # Виджет в topbar (AJAX)
    path('api/notifications/', views_library.api_notifications_list, name='api_notifications_list'),
    path('api/notifications/mark-all-read/', views_library.api_notifications_mark_all_read, name='api_notifications_mark_all_read'),

    # Модуль: сортировка элементов и публикация
    path('modules/<int:module_pk>/reorder-lessons/', views_library.reorder_lessons, name='reorder_lessons'),
    path('modules/<int:module_pk>/toggle-publish/', views_library.module_toggle_publish, name='module_toggle_publish'),

    # Библиотека контента
    path('library/', views_library.library, name='library'),
    path('api/courses/<int:course_pk>/modules/', views_library.api_course_modules, name='api_course_modules'),
    path('api/modules/<int:module_pk>/copy-to-course/', views_library.api_module_copy_to_course, name='api_module_copy_to_course'),

    # Дублирование контента
    path('duplicate/<str:content_type>/<int:pk>/', views_library.duplicate_content, name='duplicate_content'),

    # Корзина (мягкое удаление)
    path('trash/delete/<str:content_type>/<int:pk>/', views_library.trash_delete, name='trash_delete'),
    path('trash/restore/<str:content_type>/<int:pk>/', views_library.trash_restore, name='trash_restore'),
    path('trash/purge/<str:content_type>/<int:pk>/', views_library.trash_hard_delete, name='trash_hard_delete'),

    # История версий
    path('api/versions/<str:content_type>/<int:object_id>/', views_library.api_versions_list, name='api_versions_list'),
    path('api/versions/detail/<int:pk>/', views_library.api_version_detail, name='api_version_detail'),
    path('api/versions/restore/<int:pk>/', views_library.api_version_restore, name='api_version_restore'),

    # Экспорт курса
    path('courses/<int:pk>/export/', views_library.course_export, name='course_export'),
    path('analytics/export/', views.export_analytics_overview, name='export_analytics_overview'),

    path('settings/', views.settings_view, name='settings'),

    path('api/reorder-items/<int:module_pk>/', views.api_reorder_items, name='api_reorder_items'),
    path('api/module/<int:module_pk>/add-item/', views.api_module_add_item, name='api_module_add_item'),
    path('api/items/<str:item_type>/', views.api_items_list, name='api_items_list'),

    path('exercises/upload-audio/', views.exercise_upload_audio, name='exercise_upload_audio'),
    path('exercises/delete-audio/', views.exercise_delete_audio, name='exercise_delete_audio'),
    path('api/analytics/data/', views.api_analytics_data, name='api_analytics_data'),
]