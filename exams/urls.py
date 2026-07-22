from django.urls import path

from . import views

app_name = "exams"

urlpatterns = [
    path("", views.home, name="home"),
    path("exam/start/", views.start, name="start"),
    path("exam/brief/<int:session_id>/<str:part>/", views.brief, name="brief"),
    path("exam/listening/<int:session_id>/", views.listening, name="listening"),
    path("exam/reading/<int:session_id>/", views.reading, name="reading"),
    path("exam/writing/<int:session_id>/", views.writing, name="writing"),
    path("exam/done/<int:session_id>/", views.done, name="done"),
    path("exam/submit/<str:part>/", views.submit, name="submit"),
]
