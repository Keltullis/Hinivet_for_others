from django.urls import path

from . import views

app_name = 'chats'

urlpatterns = [
    path('', views.chat_list, name='chat_list'),
    path('start/<int:teacher_id>/', views.start_direct, name='start_direct'),
    path('groups/create/', views.group_create, name='group_create'),
    path('support/status/', views.support_status, name='support_status'),
    path('message/<int:message_id>/edit/', views.message_edit, name='message_edit'),
    path('message/<int:message_id>/delete/', views.message_delete, name='message_delete'),
    path('<int:room_id>/', views.chat_room, name='chat_room'),
    path('<int:room_id>/upload/', views.message_upload, name='message_upload'),
    path('<int:room_id>/add/', views.group_add_participants, name='group_add_participants'),
    path('<int:room_id>/leave/', views.leave_room, name='leave_room'),
]