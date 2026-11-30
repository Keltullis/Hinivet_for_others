from django.urls import path
from . import views

app_name = 'vocabulary'

urlpatterns = [
    # Студент
    path('', views.my_words, name='my_words'),
    path('words/add/', views.add_word_manually, name='add_word_manually'),
    path('words/<int:pk>/delete/', views.delete_user_word, name='delete_user_word'),
    path('review/', views.review, name='review'),
    path('review/submit/', views.review_submit, name='review_submit'),

    # Преподаватель (AJAX для виджета слов в упражнении)
    path('api/words/add/', views.vocabulary_add_word, name='add_word'),
    path('api/words/search/', views.vocabulary_search_words, name='search_words'),
]
