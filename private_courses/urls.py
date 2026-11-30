from django.urls import path
from . import views

app_name = 'private_courses'

urlpatterns = [
    path('reviews/', views.review_dashboard, name='review_dashboard'),
    path('reviews/course/<int:course_pk>/', views.course_submissions, name='course_submissions'),
    path('reviews/submission/<int:pk>/', views.submission_detail, name='submission_detail'),
    path('reviews/submission/<int:pk>/action/', views.submission_action, name='submission_action'),
]