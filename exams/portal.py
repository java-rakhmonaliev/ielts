"""
Student portal: register -> (instructor approves) -> log in -> sit an enrolled
mock -> see published results.

Kept separate from views.py (the anonymous, code-based school flow), which still
works unchanged. Registered students never type an exam code: the right to sit a
mock is an Enrollment tied to their account, granted by the instructor after
payment. Results stay hidden until the instructor presses Publish.
"""

import json
import secrets

from django.conf import settings
from django.contrib.auth import (
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from django.utils import timezone

from listening.models import ListeningTest
from listening.services.html_generator import generate_html as generate_listening
from reading.models import ReadingTest
from reading.services.html_generator import generate_html as generate_reading

from .models import (
    Enrollment,
    ExamSession,
    MockExam,
    OfflineBooking,
    OfflineExam,
    OfflineSpeakingSlot,
    PaymentRequest,
    SkillAttempt,
    SpeakingBooking,
    SpeakingSlot,
    Student,
    TelegramAuth,
    Voucher,
    VoucherRedemption,
    WritingPrompt,
)
from .services import bands
from .services import cefr_bands
from .services import telegram as tg
from .services import writing_ai
from .services.answer_sheet import build_answer_sheet
from .services.scoring import score_answers, word_count
from .views import SESSION_KEY, _no_store

User = get_user_model()

TG_TOKEN_KEY = "tg_auth_token"
SKILL_KEY = "skill_attempt_id"
_AUTH_BACKEND = "django.contrib.auth.backends.ModelBackend"


def landing(request):
    """The platform's public front door: the premium tariff, the sections of
    tests, and the way in. Only logged-in *students* skip to their hub — staff
    or anyone else sees the landing (so an admin can preview it)."""
    if request.user.is_authenticated and Student.objects.filter(user=request.user).exists():
        return redirect("exams:dashboard")
    return render(request, "portal/landing.html", {
        "pro_price": getattr(settings, "PRO_PRICE", ""),
        "mock_price": getattr(settings, "MOCK_PRICE", ""),
    })


def _student_for(request):
    """The Student behind the logged-in account, or None (a staff user who never
    registered as a student has no linked Student)."""
    return Student.objects.filter(user=request.user).first()


def _connect_page(request):
    if request.user.is_authenticated and Student.objects.filter(user=request.user).exists():
        return redirect("exams:dashboard")
    return render(request, "portal/connect.html", {
        "configured": bool(getattr(settings, "TELEGRAM_BOT_USERNAME", "")),
        "debug": bool(settings.DEBUG),
    })


def dev_login(request):
    """Local development bypass: instantly logs in as a local test student.

    Strictly gated to settings.DEBUG — in production (DEBUG=False) this returns 404.
    """
    from django.http import Http404
    if not settings.DEBUG:
        raise Http404("Development login is only available in local DEBUG mode.")
    user, _ = User.objects.get_or_create(username="dev_student", defaults={"is_active": True})
    student, _ = Student.objects.get_or_create(
        user=user,
        defaults={
            "full_name": "Local Test Student",
            "contact": "+998901234567",
            "telegram_id": 88888888,
            "is_pro": True,
            "full_access": True,
        }
    )
    if not student.full_access or not student.is_pro:
        student.full_access = True
        student.is_pro = True
        student.save(update_fields=["full_access", "is_pro"])
    login(request, user, backend=_AUTH_BACKEND)
    return redirect("exams:dashboard")


@require_http_methods(["GET"])
def register(request):
    return _connect_page(request)


@require_http_methods(["GET"])
def login_view(request):
    return _connect_page(request)


@require_http_methods(["POST"])
def tg_begin(request):
    """Start a verification: mint a token, hand back the bot deep-link."""
    if not getattr(settings, "TELEGRAM_BOT_USERNAME", ""):
        return JsonResponse({"error": "Telegram sign-in isn't configured yet."}, status=503)
    token = secrets.token_urlsafe(24)
    TelegramAuth.objects.create(token=token)
    request.session[TG_TOKEN_KEY] = token
    return JsonResponse({"deep_link": tg.deep_link(token)})


@require_http_methods(["GET"])
def tg_poll(request):
    """The connect page polls this until the bot marks the token verified, then
    we create/log in the account and hand back where to go."""
    token = request.session.get(TG_TOKEN_KEY)
    auth = TelegramAuth.objects.filter(token=token).first() if token else None
    if auth is None:
        return JsonResponse({"status": "expired"})
    if not auth.verified:
        return JsonResponse({"status": "waiting"})
    _login_from_telegram(request, auth)
    request.session.pop(TG_TOKEN_KEY, None)
    auth.delete()
    return JsonResponse({"status": "ok", "redirect": reverse("exams:dashboard")})


def _login_from_telegram(request, auth):
    """Match a returning student by telegram_id or create a fresh passwordless
    account, then log them in. Telegram verification is the approval — the
    account is active immediately."""
    student = (
        Student.objects.filter(telegram_id=auth.telegram_id).select_related("user").first()
        if auth.telegram_id is not None else None
    )
    if student and student.user_id:
        user = student.user
        if not user.is_active:
            user.is_active = True
            user.save(update_fields=["is_active"])
    else:
        user = User(username=f"tg{auth.telegram_id}", is_active=True)
        user.set_unusable_password()
        user.save()
        if student is None:
            Student.objects.create(
                user=user,
                full_name=auth.full_name or "Student",
                contact=auth.phone,
                telegram_id=auth.telegram_id,
            )
        else:
            student.user = user
            student.contact = auth.phone or student.contact
            student.save(update_fields=["user", "contact"])
    login(request, user, backend=_AUTH_BACKEND)
    return user


@csrf_exempt
@require_http_methods(["POST"])
def telegram_webhook(request, secret):
    """Telegram POSTs updates here. The secret is in the URL and echoed in a
    header; both must match ours or the call is rejected."""
    expected = getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "")
    if not expected or secret != expected:
        return HttpResponseForbidden("bad secret")
    header = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
    if header and header != expected:
        return HttpResponseForbidden("bad header")
    try:
        update = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return HttpResponse(status=400)
    tg.process_update(update)
    return JsonResponse({"ok": True})


@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    return redirect("exams:login")


@login_required
def dashboard(request):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")

    exam_type = request.session.get("exam_type", "ielts")
    sessions = {
        s.mock_exam_id: s
        for s in ExamSession.objects.filter(student=student, mock_exam__exam_type=exam_type).select_related("mock_exam")
    }
    has_any_session = ExamSession.objects.filter(student=student).exists()
    enrolled_ids = set(
        Enrollment.objects.filter(student=student, mock_exam__exam_type=exam_type).values_list("mock_exam_id", flat=True)
    )

    mock_ids = set(
        MockExam.objects.filter(is_active=True, published=True, exam_type=exam_type).values_list("id", flat=True)
    )
    mock_ids |= enrolled_ids | set(sessions.keys())

    in_progress, done, to_sit, locked = [], [], [], []
    for mock in MockExam.objects.filter(id__in=mock_ids, is_active=True, exam_type=exam_type).order_by("created_at"):
        session = sessions.get(mock.id)
        if session is not None:
            (done if session.status == ExamSession.Status.COMPLETED else in_progress).append(session)
            continue
        mock.buy_price = _mock_price(mock)
        unlocked = student.full_access or mock.id in enrolled_ids or not has_any_session
        (to_sit if unlocked else locked).append(mock)

    return _no_store(render(request, "portal/dashboard.html", {
        "student": student,
        "exam_type": exam_type,
        "is_cefr": exam_type == "cefr",
        "to_sit": to_sit,
        "in_progress": in_progress,
        "done": done,
        "locked": locked,
        "is_pro": student.is_pro,
        "full_access": student.full_access,
        "first_is_free": not has_any_session and not student.full_access,
        "pro_price": getattr(settings, "PRO_PRICE", ""),
        "mock_price": getattr(settings, "MOCK_PRICE", ""),
        "voucher_msg": request.session.pop("voucher_msg", ""),
    }))


def _can_start(student, mock):
    """Whether the student may begin this mock: full-access (school voucher),
    bought (enrolled), already started it, or it's their first (free) mock. Pro
    is practice-only and does NOT unlock mocks."""
    if student.full_access:
        return True
    if Enrollment.objects.filter(student=student, mock_exam=mock).exists():
        return True
    if ExamSession.objects.filter(student=student, mock_exam=mock).exists():
        return True
    return not ExamSession.objects.filter(student=student).exists()


@login_required
@require_http_methods(["POST"])
def start_mock(request, mock_id):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")

    mock = get_object_or_404(MockExam, pk=mock_id, is_active=True)
    if not _can_start(student, mock):
        return redirect("exams:dashboard")

    session = ExamSession.objects.filter(student=student, mock_exam=mock).first()
    if session and session.status == ExamSession.Status.COMPLETED:
        return redirect("exams:dashboard")
    if session is None:
        session = ExamSession.objects.create(student=student, mock_exam=mock)

    request.session[SESSION_KEY] = session.id
    return redirect("exams:listening", session_id=session.id)


def _open_payment(student, purpose, amount, label, mock_exam=None, offline_booking=None,
                  speaking_booking=None):
    """Open (or reuse) a pending payment and DM the student the card + amount.
    Returns True if we could message them (bot configured + they have Telegram)."""
    tg_id = student.telegram_id
    if not (getattr(settings, "TELEGRAM_BOT_TOKEN", "") and tg_id):
        return False
    qs = student.payment_requests.filter(
        purpose=purpose, status__in=[PaymentRequest.Status.AWAITING, PaymentRequest.Status.REVIEW])
    if mock_exam is not None:
        qs = qs.filter(mock_exam=mock_exam)
    if offline_booking is not None:
        qs = qs.filter(offline_booking=offline_booking)
    if speaking_booking is not None:
        qs = qs.filter(speaking_booking=speaking_booking)
    pr = qs.first()
    if pr is None:
        PaymentRequest.objects.create(
            student=student, purpose=purpose, amount=amount,
            mock_exam=mock_exam, offline_booking=offline_booking,
            speaking_booking=speaking_booking)
    elif pr.amount != amount:
        pr.amount = amount
        pr.save(update_fields=["amount"])
    card = getattr(settings, "PAYMENT_CARD", "")
    tg.notify_async([(tg_id, tg.payment_instructions_text(label, amount, card))])
    return True


def _pay_pending(request, amount, can_dm):
    return render(request, "portal/pay_pending.html", {
        "amount": amount,
        "card": getattr(settings, "PAYMENT_CARD", ""),
        "can_dm": can_dm,
        "bot_username": getattr(settings, "TELEGRAM_BOT_USERNAME", ""),
    })


@login_required
@require_http_methods(["POST"])
def redeem_voucher(request):
    """Redeem a school voucher for full access (unlimited practice + all mocks)."""
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    code = (request.POST.get("code") or "").strip()
    voucher = Voucher.objects.filter(code__iexact=code).first() if code else None

    if voucher and VoucherRedemption.objects.filter(voucher=voucher, student=student).exists():
        request.session["voucher_msg"] = "You've already redeemed that code — you have full access."
    elif voucher and voucher.is_redeemable():
        VoucherRedemption.objects.get_or_create(voucher=voucher, student=student)
        if not student.full_access:
            student.full_access = True
            student.save(update_fields=["full_access"])
        request.session["voucher_msg"] = "🎉 Full access unlocked — every practice test and mock is now free."
    else:
        request.session["voucher_msg"] = "That code isn't valid. Check it and try again."
    return redirect("exams:dashboard")


@login_required
@require_http_methods(["POST"])
def start_pro_payment(request):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    if student.is_pro:
        return redirect("exams:practice_catalog")
    amount = getattr(settings, "PRO_PRICE", "")
    sent = _open_payment(student, PaymentRequest.Purpose.PRO, amount, "Pro — unlimited practice")
    return _pay_pending(request, amount, sent)


@login_required
@require_http_methods(["POST"])
def start_mock_payment(request, mock_id):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    mock = get_object_or_404(MockExam, pk=mock_id, is_active=True)
    if _can_start(student, mock):
        return redirect("exams:dashboard")
    amount = _mock_price(mock)
    sent = _open_payment(student, PaymentRequest.Purpose.MOCK, amount, mock.title, mock_exam=mock)
    return _pay_pending(request, amount, sent)


def _mock_price(mock):
    key = "MOCK_PRICE" if mock.has_writing else "MINI_MOCK_PRICE"
    return getattr(settings, key, "")


@login_required
def offline_list(request):
    """CD Offline: choose a venue + time. Lists upcoming in-centre sittings the
    student can book (like the IELTS Zone 'Available Exams' page)."""
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    today = timezone.localdate()
    exams = (
        OfflineExam.objects.filter(is_active=True, date__gte=today)
        .prefetch_related("speaking_slots", "bookings")
    )
    mine = set(OfflineBooking.objects.filter(student=student).values_list("exam_id", flat=True))
    items = [{"exam": e, "booked": e.id in mine} for e in exams]
    my_bookings = (
        OfflineBooking.objects.filter(student=student)
        .select_related("exam", "speaking_slot").order_by("exam__date")
    )
    return _no_store(render(request, "portal/offline_list.html", {
        "items": items,
        "my_bookings": my_bookings,
    }))


@login_required
def offline_book(request, exam_id):
    """Confirm page for one sitting: main test time, pick a Speaking slot, agree
    to the terms, book the seat. Booking a full/second sitting is refused."""
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    exam = get_object_or_404(OfflineExam, pk=exam_id, is_active=True)
    existing = OfflineBooking.objects.filter(exam=exam, student=student).first()
    slots = list(exam.speaking_slots.all())
    error = ""

    if request.method == "POST" and existing is None:
        slot = None
        slot_id = request.POST.get("speaking_slot")
        if slot_id:
            slot = OfflineSpeakingSlot.objects.filter(pk=slot_id, exam=exam).first()
        if not request.POST.get("agree"):
            error = "Please tick the box to agree to the terms."
        elif exam.is_full:
            error = "This sitting just filled up — please choose another."
        elif slots and slot is None:
            error = "Please pick a Speaking time."
        else:
            booking = OfflineBooking.objects.create(exam=exam, student=student, speaking_slot=slot)
            _open_payment(student, PaymentRequest.Purpose.OFFLINE, exam.price or "",
                          exam.venue, offline_booking=booking)
            return redirect("exams:offline_booked", booking_id=booking.id)

    return render(request, "portal/offline_book.html", {
        "exam": exam,
        "slots": slots,
        "existing": existing,
        "error": error,
    })


@login_required
def offline_booked(request, booking_id):
    student = _student_for(request)
    booking = get_object_or_404(
        OfflineBooking.objects.select_related("exam", "speaking_slot"),
        pk=booking_id, student=student,
    )
    return render(request, "portal/offline_booked.html", {
        "booking": booking,
        "card": getattr(settings, "PAYMENT_CARD", ""),
        "bot_username": getattr(settings, "TELEGRAM_BOT_USERNAME", ""),
    })


@login_required
def speaking(request):
    """Book a Speaking slot (Pro), and see your booking + band once graded."""
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")

    error = ""
    if request.method == "POST":
        slot = SpeakingSlot.objects.filter(pk=request.POST.get("slot_id"), is_active=True).first()
        existing = SpeakingBooking.objects.filter(slot=slot, student=student).first() if slot else None
        if slot is None:
            error = "That slot is no longer available."
        elif existing and existing.confirmed:
            error = "You've already booked that slot."
        elif existing is None and slot.is_full:
            error = "That slot just filled up — please pick another."
        else:
            booking = existing or SpeakingBooking.objects.create(slot=slot, student=student)
            amount = getattr(settings, "SPEAKING_PRICE", "")
            sent = _open_payment(student, PaymentRequest.Purpose.SPEAKING, amount,
                                 f"Speaking test — {slot}", speaking_booking=booking)
            return _pay_pending(request, amount, sent)

    my_bookings = (
        SpeakingBooking.objects.filter(student=student)
        .select_related("slot").order_by("-slot__starts_at")
    )
    booked_slot_ids = {b.slot_id for b in my_bookings}
    slots = [
        s for s in SpeakingSlot.objects.filter(is_active=True, starts_at__gte=timezone.now())
        if not s.is_full and s.id not in booked_slot_ids
    ]
    return render(request, "portal/speaking.html", {
        "student": student,
        "slots": slots,
        "my_bookings": my_bookings,
        "error": error,
        "speaking_price": getattr(settings, "SPEAKING_PRICE", ""),
    })


def _skill_unlocked(student, skill, exam_type="ielts"):
    """The first attempt in a skill is free; after that it needs Pro (or full
    access from a school voucher)."""
    if student.is_pro or student.full_access:
        return True
    return not student.skill_attempts.filter(skill=skill, exam_type=exam_type, completed=True).exists()


def _catalog_items(student, skill, tests, exam_type="ielts"):
    unlocked = _skill_unlocked(student, skill, exam_type)
    mine = {
        (a.listening_test_id or a.reading_test_id or a.writing_prompt_id): a
        for a in student.skill_attempts.filter(skill=skill, exam_type=exam_type).order_by("created_at")
    }
    items = []
    for test in tests:
        attempt = mine.get(test.id)
        if attempt and attempt.completed:
            state = "done"
        elif attempt:
            state = "resume"
        elif unlocked:
            state = "open"
        else:
            state = "locked"

        if exam_type == "cefr":
            band = attempt.cefr_level if (attempt and attempt.completed and attempt.cefr_level) else None
            level_label = "Level"
        else:
            band = (
                bands.fmt(attempt.band)
                if attempt and attempt.completed and attempt.band is not None else None
            )
            level_label = "Band"
        items.append({
            "test": test,
            "state": state,
            "attempt": attempt,
            "band": band,
            "level_label": level_label,
            "cefr_score": getattr(attempt, "cefr_score", None) if attempt else None,
        })
    return items


def _catalog_stats(items):
    """Small header numbers for a skill: how many done out of how many tests."""
    return {"total": len(items), "done": sum(1 for it in items if it["state"] == "done")}


@login_required
def practice_catalog(request):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    exam_type = request.session.get("exam_type", "ielts")
    listening = _catalog_items(student, "listening",
        ListeningTest.objects.filter(status=ListeningTest.Status.GENERATED, published=True, exam_type=exam_type).order_by("-created_at"), exam_type=exam_type)
    reading = _catalog_items(student, "reading",
        ReadingTest.objects.filter(status=ReadingTest.Status.GENERATED, published=True, exam_type=exam_type).order_by("-created_at"), exam_type=exam_type)
    writing = _catalog_items(student, "writing",
        WritingPrompt.objects.filter(published=True, exam_type=exam_type).order_by("-created_at"), exam_type=exam_type)
    return _no_store(render(request, "portal/practice_catalog.html", {
        "student": student,
        "is_pro": student.is_pro or student.full_access,
        "full_access": student.full_access,
        "exam_type": exam_type,
        "is_cefr": exam_type == "cefr",
        "listening": listening,
        "reading": reading,
        "writing": writing,
        "stats": {
            "listening": _catalog_stats(listening),
            "reading": _catalog_stats(reading),
            "writing": _catalog_stats(writing),
        },
        "pro_price": getattr(settings, "PRO_PRICE", ""),
        "upgrade_url": getattr(settings, "PRO_UPGRADE_URL", ""),
    }))


def _existing_attempt(student, skill, test):
    return student.skill_attempts.filter(skill=skill, **{f"{skill}_test" if skill != "writing" else "writing_prompt": test}).first()


@login_required
@require_http_methods(["POST"])
def practice_start(request, skill, test_id):
    """Begin (or resume) a Listening/Reading practice."""
    student = _student_for(request)
    if student is None or skill not in ("listening", "reading"):
        return redirect("exams:practice_catalog")
    model = ListeningTest if skill == "listening" else ReadingTest
    test = get_object_or_404(model, pk=test_id, status=model.Status.GENERATED, published=True)

    attempt = _existing_attempt(student, skill, test)
    if attempt and attempt.completed:
        return redirect("exams:practice_result", attempt_id=attempt.id)
    if attempt is None:
        test_type = getattr(test, "exam_type", "ielts")
        if not _skill_unlocked(student, skill, test_type):
            return redirect("exams:practice_catalog")
        attempt = SkillAttempt.objects.create(
            student=student, skill=skill, exam_type=test_type, **{f"{skill}_test": test}
        )
    request.session[SKILL_KEY] = attempt.id
    return redirect("exams:skill_take", attempt_id=attempt.id)


@login_required
def practice_take(request, attempt_id):
    from django.middleware.csrf import get_token
    student = _student_for(request)
    attempt = get_object_or_404(SkillAttempt, pk=attempt_id, student=student)
    if attempt.completed or attempt.skill not in ("listening", "reading"):
        return redirect("exams:practice_result", attempt_id=attempt.id)
    request.session[SKILL_KEY] = attempt.id
    test = attempt.listening_test if attempt.skill == "listening" else attempt.reading_test
    session_ctx = {
        "sessionId": attempt.id,
        "studentName": student.full_name,
        "submitUrl": reverse("exams:practice_skill_submit"),
        "csrfToken": get_token(request),
        "showResults": False,
        "practice": True,
    }
    generate = generate_listening if attempt.skill == "listening" else generate_reading
    html = generate(test, session=session_ctx, request=request)
    return _no_store(HttpResponse(html))


@login_required
@require_http_methods(["POST"])
def practice_skill_submit(request):
    student = _student_for(request)
    attempt = SkillAttempt.objects.filter(pk=request.session.get(SKILL_KEY), student=student).first()
    if attempt is None or attempt.skill not in ("listening", "reading"):
        return JsonResponse({"error": "Not found."}, status=404)
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON."}, status=400)
    answers = payload.get("answers") or {}
    test = attempt.listening_test if attempt.skill == "listening" else attempt.reading_test
    score, total = score_answers(test.extracted_data, answers)
    is_cefr = getattr(test, "exam_type", "ielts") == "cefr" or attempt.exam_type == "cefr"
    attempt.answers = answers
    attempt.score = score
    attempt.total = total
    if is_cefr:
        from .services import cefr_bands
        attempt.exam_type = "cefr"
        attempt.cefr_score = cefr_bands.raw_to_cefr_score(score, total or 35)
        attempt.cefr_level = cefr_bands.score_to_cefr_level(attempt.cefr_score)
        attempt.band = None
    else:
        scale = bands.LISTENING if attempt.skill == "listening" else bands.READING
        attempt.band = bands.raw_to_band(score, scale)
    attempt.completed = True
    attempt.save()
    request.session.pop(SKILL_KEY, None)
    return JsonResponse({"next": reverse("exams:practice_result", args=[attempt.id])})


@login_required
@require_http_methods(["POST"])
def practice_writing_start(request, prompt_id):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")
    prompt = get_object_or_404(WritingPrompt, pk=prompt_id, published=True)
    attempt = _existing_attempt(student, "writing", prompt)
    if attempt and attempt.completed:
        return redirect("exams:practice_result", attempt_id=attempt.id)
    if attempt is None:
        p_type = getattr(prompt, "exam_type", "ielts")
        if not _skill_unlocked(student, "writing", p_type):
            return redirect("exams:practice_catalog")
        attempt = SkillAttempt.objects.create(
            student=student, skill="writing", writing_prompt=prompt, exam_type=p_type
        )
    request.session[SKILL_KEY] = attempt.id
    return redirect("exams:practice_writing_take", attempt_id=attempt.id)


@login_required
def practice_writing_take(request, attempt_id):
    student = _student_for(request)
    attempt = get_object_or_404(SkillAttempt, pk=attempt_id, student=student, skill="writing")
    if attempt.completed:
        return redirect("exams:practice_result", attempt_id=attempt.id)
    request.session[SKILL_KEY] = attempt.id
    prompt = attempt.writing_prompt
    is_cefr = getattr(prompt, "exam_type", "ielts") == "cefr" or attempt.exam_type == "cefr"
    tpl = "portal/practice_cefr_writing.html" if is_cefr else "portal/practice_writing.html"
    return _no_store(render(request, tpl, {
        "attempt": attempt,
        "prompt": prompt,
        "submit_url": reverse("exams:practice_writing_submit"),
    }))


@login_required
@require_http_methods(["POST"])
def practice_writing_submit(request):
    student = _student_for(request)
    attempt = SkillAttempt.objects.filter(
        pk=request.session.get(SKILL_KEY), student=student, skill="writing"
    ).first()
    if attempt is None:
        return JsonResponse({"error": "Not found."}, status=404)
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON."}, status=400)
    t1 = payload.get("task1_text") or ""
    t2 = payload.get("task2_text") or ""
    attempt.task1_text = t1
    attempt.task2_text = t2
    attempt.completed = True
    attempt.ai_detail = {}
    attempt.save()
    mark_writing_attempt_async(attempt.id)
    request.session.pop(SKILL_KEY, None)
    return JsonResponse({"next": reverse("exams:practice_result", args=[attempt.id])})


def _task1_image_bytes(prompt):
    """(bytes, mime) of the Task-1 visual, or None — so the examiner can check the
    figures the candidate reported against the chart."""
    field = getattr(prompt, "task1_image", None)
    if not field:
        return None
    try:
        import mimetypes
        field.open("rb")
        data = field.read()
        field.close()
        mime = mimetypes.guess_type(field.name)[0] or "image/png"
        return (data, mime)
    except Exception:
        return None


def _mark_writing_attempt(attempt):
    """Run the structured examiner (Claude) on both tasks and store bands + detail
    on the attempt. Best effort — on failure it records an 'error' sentinel so the
    result page stops waiting instead of polling forever."""
    from .services import writing_examiner as examiner
    t1, t2 = attempt.task1_text, attempt.task2_text
    if not (getattr(settings, "ANTHROPIC_API_KEY", "") and (t1.strip() or t2.strip())):
        attempt.ai_detail = {"error": "unavailable"}
        attempt.save(update_fields=["ai_detail"])
        return
    prompt = attempt.writing_prompt
    detail, b1, b2 = {}, None, None
    try:
        if t1.strip():
            m1 = examiner.mark_essay("task1_academic", getattr(prompt, "task1_question", ""),
                                     t1, word_count(t1), image=_task1_image_bytes(prompt),
                                     provider="claude")
            detail["task1"] = m1
            b1 = m1["overall_band"]
        if t2.strip():
            m2 = examiner.mark_essay("task2", getattr(prompt, "task2_question", ""),
                                     t2, word_count(t2), provider="claude")
            detail["task2"] = m2
            b2 = m2["overall_band"]
    except (examiner.ExaminerUnavailable, examiner.ExaminerNotConfigured):
        if not detail:
            detail = {"error": "unavailable"}
    attempt.ai_detail = detail
    if b1 is not None and b2 is not None:
        attempt.band = bands.writing_band(b1, b2)
    elif b2 is not None:
        attempt.band = bands.round_half_band(b2)
    elif b1 is not None:
        attempt.band = bands.round_half_band(b1)
    attempt.ai_feedback = (detail.get("task2", {}).get("examiner_note")
                           or detail.get("task1", {}).get("examiner_note") or "")
    if attempt.exam_type == "cefr":
        from .services import cefr_bands
        attempt.cefr_score = cefr_bands.band_to_cefr_score(attempt.band)
        attempt.cefr_level = cefr_bands.score_to_cefr_level(attempt.cefr_score)
        attempt.save(update_fields=["ai_detail", "band", "ai_feedback", "cefr_score", "cefr_level"])
    else:
        attempt.save(update_fields=["ai_detail", "band", "ai_feedback"])


def mark_writing_attempt_async(attempt_id):
    """Mark a practice writing attempt in a background thread so the student's
    submission returns instantly (the result page polls until the band lands).
    Gunicorn runs gthread workers, so a daemon thread here is fine."""
    import threading

    from django.db import connections

    def _target():
        try:
            attempt = SkillAttempt.objects.get(pk=attempt_id)
            _mark_writing_attempt(attempt)
        except Exception:
            pass
        finally:
            connections.close_all()

    threading.Thread(target=_target, daemon=True).start()


def _below_band7(mark):
    """A task is worth rewriting only if it's under Band 7 — no point 'improving'
    a 7+ essay down to a Band-7 model answer."""
    try:
        return bool(mark) and float(mark.get("overall_band") or 0) < 7
    except (TypeError, ValueError):
        return False


@login_required
def practice_result(request, attempt_id):
    student = _student_for(request)
    attempt = get_object_or_404(SkillAttempt, pk=attempt_id, student=student)
    is_cefr = getattr(attempt, "exam_type", "ielts") == "cefr"
    if is_cefr:
        score_display = attempt.cefr_level or "—"
    else:
        score_display = bands.fmt(attempt.band) if attempt.band is not None else "—"
    ctx = {
        "attempt": attempt,
        "band": score_display,
        "is_cefr": is_cefr,
    }
    if attempt.skill in ("listening", "reading"):
        test = attempt.listening_test if attempt.skill == "listening" else attempt.reading_test
        ctx["rows"] = build_answer_sheet(test.extracted_data, attempt.answers)
        pct = round(100 * attempt.score / attempt.total) if attempt.total else 0
        ctx["pct"] = pct
    elif attempt.skill == "writing":
        d = attempt.ai_detail or {}
        has_mark = bool(d.get("task1") or d.get("task2"))
        pending = attempt.completed and not has_mark and "error" not in d
        ctx["wf"] = {
            "tasks": [
                {"label": "Task 1", "mark": d.get("task1"), "rewrite": d.get("rewrite1")},
                {"label": "Task 2", "mark": d.get("task2"), "rewrite": d.get("rewrite2")},
            ],
            "has_mark": has_mark,
            "pending": pending,
            "has_rewrite": bool(d.get("rewrite1") or d.get("rewrite2")),
            "can_rewrite": bool(getattr(settings, "ANTHROPIC_API_KEY", ""))
                           and (_below_band7(d.get("task1")) or _below_band7(d.get("task2"))),
            "rewrite_url": reverse("exams:practice_rewrite", args=[attempt.id]),
        }
        ctx["writing_pending"] = pending
    return render(request, "portal/practice_result.html", ctx)


@login_required
@require_http_methods(["POST"])
def practice_rewrite(request, attempt_id):
    """Generate the Band-7 rewrite of the essays on demand, store it, and return
    ok — the result page reloads to render it."""
    student = _student_for(request)
    attempt = get_object_or_404(SkillAttempt, pk=attempt_id, student=student, skill="writing")
    from .services import writing_examiner as examiner
    if not getattr(settings, "ANTHROPIC_API_KEY", ""):
        return JsonResponse({"error": "The rewrite service isn't available."}, status=503)
    detail = dict(attempt.ai_detail or {})
    prompt = attempt.writing_prompt
    try:
        if attempt.task1_text.strip() and "rewrite1" not in detail and _below_band7(detail.get("task1")):
            detail["rewrite1"] = examiner.rewrite_to_band7(
                "task1_academic", getattr(prompt, "task1_question", ""), attempt.task1_text,
                word_count(attempt.task1_text), marking=detail.get("task1"),
                image=_task1_image_bytes(prompt), provider="claude")
        if attempt.task2_text.strip() and "rewrite2" not in detail and _below_band7(detail.get("task2")):
            detail["rewrite2"] = examiner.rewrite_to_band7(
                "task2", getattr(prompt, "task2_question", ""), attempt.task2_text,
                word_count(attempt.task2_text), marking=detail.get("task2"), provider="claude")
    except (examiner.ExaminerUnavailable, examiner.ExaminerNotConfigured) as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    attempt.ai_detail = detail
    attempt.save(update_fields=["ai_detail"])
    return JsonResponse({"ok": True})


@login_required
def profile(request):
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")

    msg = error = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "details":
            name = (request.POST.get("full_name") or "").strip()
            if not name:
                error = "Please enter your name."
            else:
                student.full_name = name
                student.contact = (request.POST.get("contact") or "").strip()
                student.save(update_fields=["full_name", "contact"])
                msg = "Profile saved."
        elif action == "password":
            current = request.POST.get("current_password") or ""
            new = request.POST.get("new_password") or ""
            if not request.user.check_password(current):
                error = "Your current password is incorrect."
            elif len(new) < 6:
                error = "Your new password must be at least 6 characters."
            else:
                request.user.set_password(new)
                request.user.save()
                update_session_auth_hash(request, request.user)
                msg = "Password changed."

    return render(request, "portal/profile.html", {
        "student": student, "msg": msg, "error": error,
    })


@login_required
def result(request, session_id):
    student = _student_for(request)
    session = get_object_or_404(
        ExamSession.objects.select_related(
            "mock_exam__listening_test", "mock_exam__reading_test",
            "listening_result", "reading_result", "writing_result",
        ),
        pk=session_id,
    )
    if session.student_id != (student.id if student else None):
        return redirect("exams:dashboard")
    if not session.results_published:
        return render(request, "portal/result_pending.html", {"session": session})

    def fmt(v):
        return bands.fmt(v) if v is not None else "—"

    lr = getattr(session, "listening_result", None)
    rr = getattr(session, "reading_result", None)
    wr = getattr(session, "writing_result", None)

    is_self_serve = session.sitting_id is None
    has_writing = session.mock_exam.has_writing
    is_cefr = session.is_cefr
    writing_pending = bool(wr) and session.writing_band is None \
        and wr.ai_assessed_at is None and bool(wr.task1_word_count or wr.task2_word_count)

    present = [session.listening_band, session.reading_band]
    if has_writing:
        present.append(session.writing_band)
    if not is_self_serve:
        present.append(session.speaking_band)

    if is_cefr:
        l_band = f"{session.cefr_listening_score} pts" if session.cefr_listening_score is not None else "—"
        l_score = f"{lr.score}/35" if lr else None
        r_band = f"{session.cefr_reading_score} pts" if session.cefr_reading_score is not None else "—"
        r_score = f"{rr.score}/35" if rr else None
        w_band = f"{session.cefr_writing_score} pts" if session.cefr_writing_score is not None else "—"
        overall_val = f"{session.cefr_overall_score} pts" if session.cefr_overall_score is not None else "—"
        overall_level = session.cefr_overall_level
    else:
        l_band = fmt(session.listening_band)
        l_score = f"{lr.score}/40" if lr else None
        r_band = fmt(session.reading_band)
        r_score = f"{rr.score}/40" if rr else None
        w_band = fmt(session.writing_band)
        overall_val = fmt(bands.overall_present(present)) if present else "—"
        overall_level = None

    skills = [
        {
            "key": "listening", "name": "Listening", "band": l_band,
            "kind": "sheet", "score": l_score,
            "rows": build_answer_sheet(session.mock_exam.listening_test.extracted_data, lr.answers) if lr else [],
        },
        {
            "key": "reading", "name": "Reading", "band": r_band,
            "kind": "sheet", "score": r_score,
            "rows": build_answer_sheet(session.mock_exam.reading_test.extracted_data, rr.answers) if rr else [],
        },
    ]
    if has_writing:
        skills.append({
            "key": "writing", "name": "Writing", "band": w_band,
            "kind": "writing",
            "pending": writing_pending,
            "feedback": (wr.ai_feedback if wr else "") or "",
            "task1_band": (f"{wr.cefr_score} pts" if is_cefr and wr and wr.cefr_score else fmt(wr.task1_band) if wr else "—"),
            "task2_band": fmt(wr.task2_band) if wr and not is_cefr else "—",
            "task1_text": wr.task1_text if wr else "",
            "task2_text": wr.task2_text if wr else "",
        })
    if not is_self_serve:
        sp_band = f"{session.cefr_speaking_score} pts" if is_cefr else (fmt(float(session.speaking_band)) if session.speaking_band is not None else "—")
        skills.append({
            "key": "speaking", "name": "Speaking",
            "band": sp_band,
            "kind": "band",
        })

    wf = None
    if wr and has_writing:
        d = wr.ai_detail or {}
        wf = {
            "tasks": [
                {"label": "Task 1", "mark": d.get("task1"), "rewrite": d.get("rewrite1")},
                {"label": "Task 2", "mark": d.get("task2"), "rewrite": d.get("rewrite2")},
            ],
            "has_mark": bool(d.get("task1") or d.get("task2")),
            "has_rewrite": bool(d.get("rewrite1") or d.get("rewrite2")),
            "can_rewrite": bool(getattr(settings, "ANTHROPIC_API_KEY", ""))
                           and (_below_band7(d.get("task1")) or _below_band7(d.get("task2"))),
            "rewrite_url": reverse("exams:mock_rewrite", args=[session.id]),
        }

    return render(request, "portal/result.html", {
        "session": session,
        "skills": skills,
        "wf": wf,
        "overall": overall_val,
        "overall_level": overall_level,
        "is_cefr": is_cefr,
        "writing_pending": writing_pending,
    })


@login_required
@require_http_methods(["POST"])
def mock_rewrite(request, session_id):
    """On-demand Band-7 rewrite of a mock's Writing tasks (Claude), stored on the
    WritingResult; the result page reloads to render it."""
    student = _student_for(request)
    session = get_object_or_404(ExamSession, pk=session_id)
    if session.student_id != (student.id if student else None) or not session.results_published:
        return JsonResponse({"error": "Not available."}, status=404)
    wr = getattr(session, "writing_result", None)
    if wr is None or not getattr(settings, "ANTHROPIC_API_KEY", ""):
        return JsonResponse({"error": "The rewrite service isn't available."}, status=503)
    from .services import writing_examiner as examiner
    from .services.writing_ai import _task1_image_bytes
    prompt = session.mock_exam.writing_prompt
    detail = dict(wr.ai_detail or {})
    try:
        if (wr.task1_text or "").strip() and "rewrite1" not in detail and _below_band7(detail.get("task1")):
            detail["rewrite1"] = examiner.rewrite_to_band7(
                "task1_academic", getattr(prompt, "task1_question", ""), wr.task1_text,
                wr.task1_word_count, marking=detail.get("task1"),
                image=_task1_image_bytes(prompt), provider="claude")
        if (wr.task2_text or "").strip() and "rewrite2" not in detail and _below_band7(detail.get("task2")):
            detail["rewrite2"] = examiner.rewrite_to_band7(
                "task2", getattr(prompt, "task2_question", ""), wr.task2_text,
                wr.task2_word_count, marking=detail.get("task2"), provider="claude")
    except (examiner.ExaminerUnavailable, examiner.ExaminerNotConfigured) as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    wr.ai_detail = detail
    wr.save(update_fields=["ai_detail"])
    return JsonResponse({"ok": True})
