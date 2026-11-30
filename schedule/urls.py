from django.urls import path

from . import views

app_name = 'schedule'

urlpatterns = [
    # Студент: просмотр расписания
    path('', views.schedule_view, name='view'),
    path('api/teachers/', views.api_teacher_search, name='api_teacher_search'),

    # Преподаватель: управление своим расписанием
    path('my/', views.my_schedule, name='my'),
    path('my/add/', views.entry_create, name='entry_create'),
    path('my/<int:pk>/update/', views.entry_update, name='entry_update'),
    path('my/<int:pk>/delete/', views.entry_delete, name='entry_delete'),
]
