from django.urls import path

from . import views

app_name = 'sitesearch'

urlpatterns = [
    path('', views.global_search, name='global'),
]
