from django.urls import path

from . import views

app_name = 'events'

urlpatterns = [
    # Пользователи
    path('', views.event_list, name='list'),
    path('<int:pk>/', views.event_arena, name='arena'),

    # Косметика (награды за ивенты)
    path('cosmetics/', views.my_cosmetics, name='my_cosmetics'),
    path('cosmetics/set/', views.set_cosmetic, name='set_cosmetic'),

    # Модератор
    path('manage/', views.manage_list, name='manage'),
    path('manage/create/', views.event_create, name='create'),
    path('manage/<int:pk>/edit/', views.event_edit, name='edit'),
    path('manage/<int:pk>/delete/', views.event_delete, name='delete'),
    path('manage/<int:pk>/announce/', views.event_announce, name='announce'),
    path('manage/<int:pk>/questions/', views.manage_questions, name='manage_questions'),
    path('manage/<int:pk>/questions/save/', views.save_questions, name='save_questions'),
    path('manage/<int:pk>/host/', views.event_host, name='host'),
]
