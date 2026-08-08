from django.urls import path

from . import portal, views

app_name = "exams"

urlpatterns = [
    # The platform is the homepage now; the school's exam-code flow moves under
    # /exam/ (its sub-routes were already there).
    path("", portal.landing, name="landing"),
    path("exam/", views.home, name="home"),
    # Student portal (registered accounts): register -> approve -> sit -> results.
    path("account/register/", portal.register, name="register"),
    path("account/login/", portal.login_view, name="login"),
    path("account/logout/", portal.logout_view, name="logout"),
    # Passwordless phone verification via the Telegram bot.
    path("account/telegram/begin/", portal.tg_begin, name="tg_begin"),
    path("account/telegram/poll/", portal.tg_poll, name="tg_poll"),
    path("account/telegram/webhook/<str:secret>/", portal.telegram_webhook, name="telegram_webhook"),
    path("my/", portal.dashboard, name="dashboard"),
    path("my/profile/", portal.profile, name="profile"),
    path("my/speaking/", portal.speaking, name="speaking"),
    path("my/start/<int:mock_id>/", portal.start_mock, name="start_mock"),
    path("my/result/<int:session_id>/", portal.result, name="result"),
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
