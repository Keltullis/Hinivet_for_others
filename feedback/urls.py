from django.urls import path

from . import views

app_name = "feedback"

urlpatterns = [
    path("roadmap/", views.roadmap, name="roadmap"),
    path("submit/", views.submit_feedback, name="submit_feedback"),
    path("idea/submit/", views.submit_idea, name="submit_idea"),
    path("idea/<int:idea_id>/vote/", views.vote, name="vote"),
]
