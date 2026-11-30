from django.urls import path
from . import views

app_name = 'socialmedia'

urlpatterns = [
    # Основные страницы
    path('reels/', views.reels_gallery, name='reels_gallery'),
    path('reels/feed/', views.reels_feed, name='reels_feed'),
    path('reels/create/', views.create_reel, name='create_reel'),
    path('reels/<uuid:reel_id>/', views.reel_detail, name='reel_detail'),

    # Действия с рилсом
    path('reels/<uuid:reel_id>/like/', views.toggle_like, name='toggle_like'),
    path('reels/<uuid:reel_id>/comment/', views.add_comment, name='add_comment'),
    path('reels/<uuid:reel_id>/delete/', views.delete_reel, name='delete_reel'),
    path('reels/<uuid:reel_id>/view-time/', views.record_view_time, name='record_view_time'),
    path('reels/<uuid:reel_id>/status/', views.reel_status, name='reel_status'),

    # Действия с комментариями
    path('comments/<uuid:comment_id>/like/', views.toggle_comment_like, name='toggle_comment_like'),
    path('comments/<uuid:comment_id>/delete/', views.delete_comment, name='delete_comment'),

    # API
    path('api/reels/', views.api_reels_list, name='api_reels_list'),
    path('api/reels/<uuid:reel_id>/comments/', views.api_reel_comments, name='api_reel_comments'),
]
