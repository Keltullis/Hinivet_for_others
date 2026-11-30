from django.urls import path

from . import views

app_name = 'boards'

urlpatterns = [
    # Преподаватель
    path('teacher/', views.teacher_boards, name='teacher_boards'),
    path('teacher/create/', views.board_create, name='board_create'),
    path('<uuid:board_id>/toggle-edit/', views.board_toggle_edit, name='toggle_edit'),
    path('<uuid:board_id>/key/set/', views.board_set_key, name='set_key'),
    path('<uuid:board_id>/key/remove/', views.board_remove_key, name='remove_key'),
    path('<uuid:board_id>/clear/', views.board_clear, name='clear'),
    path('<uuid:board_id>/close/', views.board_close, name='close'),
    path('<uuid:board_id>/reopen/', views.board_reopen, name='reopen'),
    path('<uuid:board_id>/delete/', views.board_delete, name='delete'),
    path('<uuid:board_id>/rename/', views.board_rename, name='rename'),

    # Студент
    path('course/<int:course_id>/active/', views.course_active_boards, name='course_active_boards'),
    path('<uuid:board_id>/join/', views.board_join, name='join'),

    # Общее
    path('<uuid:board_id>/', views.board_page, name='board'),
    path('<uuid:board_id>/images/upload/', views.image_upload, name='image_upload'),
    path('<uuid:board_id>/images/<uuid:image_id>/', views.image_serve, name='image'),
]
