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
    path("account/dev-login/", portal.dev_login, name="dev_login"),
    # Passwordless phone verification via the Telegram bot.
    path("account/telegram/begin/", portal.tg_begin, name="tg_begin"),
    path("account/telegram/poll/", portal.tg_poll, name="tg_poll"),
    path("account/telegram/webhook/<str:secret>/", portal.telegram_webhook, name="telegram_webhook"),
    path("my/", portal.dashboard, name="dashboard"),
    path("my/profile/", portal.profile, name="profile"),
    path("my/speaking/", portal.speaking, name="speaking"),
    # Redeem a school voucher for full access.
    path("my/redeem/", portal.redeem_voucher, name="redeem_voucher"),
    # Bot-confirmed payments (manual card payment, no gateway).
    path("my/pro/pay/", portal.start_pro_payment, name="start_pro_payment"),
    path("my/mock/<int:mock_id>/pay/", portal.start_mock_payment, name="start_mock_payment"),
    # CD Offline — supervised exam at the centre: choose a venue + time, book.
    path("offline/", portal.offline_list, name="offline"),
    path("offline/<int:exam_id>/book/", portal.offline_book, name="offline_book"),
    path("offline/booked/<int:booking_id>/", portal.offline_booked, name="offline_booked"),
    # Single-skill practice catalogue (instant results, first of each free).
    # Specific routes first — the generic <skill>/<id>/start/ must come last so
    # it doesn't swallow /writing/<id>/start/ etc.
    path("my/practice/", portal.practice_catalog, name="practice_catalog"),
    path("my/practice/writing/<int:prompt_id>/start/", portal.practice_writing_start, name="practice_writing_start"),
    path("my/practice/writing/take/<int:attempt_id>/", portal.practice_writing_take, name="practice_writing_take"),
    path("my/practice/writing/submit/", portal.practice_writing_submit, name="practice_writing_submit"),
    path("my/practice/take/<int:attempt_id>/", portal.practice_take, name="skill_take"),
    path("my/practice/submit/", portal.practice_skill_submit, name="practice_skill_submit"),
    path("my/practice/result/<int:attempt_id>/", portal.practice_result, name="practice_result"),
    path("my/practice/rewrite/<int:attempt_id>/", portal.practice_rewrite, name="practice_rewrite"),
    path("my/practice/<str:skill>/<int:test_id>/start/", portal.practice_start, name="practice_start"),
    path("my/start/<int:mock_id>/", portal.start_mock, name="start_mock"),
    path("my/result/<int:session_id>/", portal.result, name="result"),
    path("my/result/<int:session_id>/rewrite/", portal.mock_rewrite, name="mock_rewrite"),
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
