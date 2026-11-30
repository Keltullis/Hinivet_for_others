from django.urls import path

from . import views

app_name = "live_lessons"

urlpatterns = [
    # Teacher: управление уроками курса
    path("course/<int:course_id>/lessons/", views.lesson_list, name="lesson_list"),
    path("course/<int:course_id>/create/", views.lesson_create, name="lesson_create"),
    path("lesson/<uuid:room_code>/edit/", views.lesson_edit, name="lesson_edit"),
    path("lesson/<uuid:room_code>/cancel/", views.lesson_cancel, name="lesson_cancel"),
    path("lesson/<uuid:room_code>/delete/", views.lesson_delete, name="lesson_delete"),
    path("lesson/<uuid:room_code>/reopen/", views.lesson_reopen, name="lesson_reopen"),
    # Teacher: комната и итоги
    path(
        "lesson/<uuid:room_code>/room/",
        views.lesson_room_teacher,
        name="lesson_room_teacher",
    ),
    path(
        "lesson/<uuid:room_code>/summary/",
        views.lesson_summary,
        name="lesson_summary",
    ),
    # Teacher: викторина
    path(
        "lesson/<uuid:room_code>/quiz/",
        views.quiz_builder,
        name="quiz_builder",
    ),
    path("lesson/<uuid:room_code>/quiz/save/", views.quiz_save, name="quiz_save"),
    path(
        "lesson/<uuid:room_code>/quiz/participant/<int:participant_id>/history/",
        views.quiz_participant_history,
        name="quiz_participant_history",
    ),
    # Student
    path("lesson/<uuid:room_code>/join/", views.lesson_join, name="lesson_join"),
    path("lesson/<uuid:room_code>/review/", views.lesson_review, name="lesson_review"),
    # API
    path(
        "api/course/<int:course_id>/status/",
        views.course_lesson_status,
        name="course_lesson_status",
    ),
]
