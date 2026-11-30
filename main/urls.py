from django.urls import path
from .views import home, ivent, books, social, post_detail, toggle_like

app_name = 'main'

urlpatterns = [
    path('', home, name='home'),
    path('ivent/', ivent, name='ivent'),
    path('books/', books, name='books'),
    path('social/', social, name='social'),
    path('social/post/<int:post_id>/', post_detail, name='post_detail'),
    path('social/post/<int:post_id>/like/', toggle_like, name='toggle_like'),
]
