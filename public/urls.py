from django.urls import path
from . import views

app_name = 'public'

urlpatterns = [
    path('<str:username>/', views.public_profile, name='public_profile'),
]
