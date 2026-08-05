from django.urls import path

from . import views

app_name = "exams"

urlpatterns = [
    path("", views.home, name="home"),
    path("exam/start/", views.start, name="start"),
    path("exam/listening/<int:session_id>/", views.listening, name="listening"),
    path("exam/reading/<int:session_id>/", views.reading, name="reading"),
    path("exam/writing/<int:session_id>/", views.writing, name="writing"),
    path("exam/done/<int:session_id>/", views.done, name="done"),
    path("exam/submit/<str:part>/", views.submit, name="submit"),
    # Practice drills — single-skill practice, scored on the spot.
    path("practice/<slug:slug>/", views.practice, name="practice"),
    path("practice/<slug:slug>/take/", views.practice_take, name="practice_take"),
    path("practice/<slug:slug>/submit/", views.practice_submit, name="practice_submit"),
    path("practice/<slug:slug>/results/", views.practice_results, name="practice_results"),
]
