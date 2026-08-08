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

from .models import (
    Enrollment,
    ExamSession,
    MockExam,
    SpeakingBooking,
    SpeakingSlot,
    Student,
    TelegramAuth,
)
from .services import bands
from .services import telegram as tg
from .views import SESSION_KEY

User = get_user_model()

# The pending TelegramAuth token is stashed here while the user verifies in the
# bot; the poll endpoint reads it back.
TG_TOKEN_KEY = "tg_auth_token"
_AUTH_BACKEND = "django.contrib.auth.backends.ModelBackend"


def landing(request):
    """The platform's public front door: the premium tariff, the sections of
    tests, and the way in. Only logged-in *students* skip to their hub — staff
    or anyone else sees the landing (so an admin can preview it)."""
    if request.user.is_authenticated and Student.objects.filter(user=request.user).exists():
        return redirect("exams:dashboard")
    # Price is kept out of the template so it can change without a redeploy
    # (env var now; a config model later).
    return render(request, "portal/landing.html", {
        "pro_price": getattr(settings, "PRO_PRICE", ""),
    })


def _student_for(request):
    """The Student behind the logged-in account, or None (a staff user who never
    registered as a student has no linked Student)."""
    return Student.objects.filter(user=request.user).first()


# ---------------------------------------------------------------------------
# Auth — passwordless, via the Telegram bot. Register and log in are the same
# "Continue with Telegram" gesture: a returning user is matched by telegram_id,
# a new one is created on the spot. See exams/services/telegram.py.
# ---------------------------------------------------------------------------
def _connect_page(request):
    if request.user.is_authenticated and Student.objects.filter(user=request.user).exists():
        return redirect("exams:dashboard")
    return render(request, "portal/connect.html", {
        "configured": bool(getattr(settings, "TELEGRAM_BOT_USERNAME", "")),
    })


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


# ---------------------------------------------------------------------------
# Portal
# ---------------------------------------------------------------------------
@login_required
def dashboard(request):
    student = _student_for(request)
    if student is None:
        # A staff/admin user with no student record — send them to the admin.
        return redirect("admin:index")

    sessions = {
        s.mock_exam_id: s
        for s in ExamSession.objects.filter(student=student).select_related("mock_exam")
    }
    has_any_session = bool(sessions)
    enrolled_ids = set(
        Enrollment.objects.filter(student=student).values_list("mock_exam_id", flat=True)
    )

    in_progress, done, to_sit, locked = [], [], [], []
    for mock in MockExam.objects.filter(is_active=True).order_by("created_at"):
        session = sessions.get(mock.id)
        if session is not None:
            (done if session.status == ExamSession.Status.COMPLETED else in_progress).append(session)
            continue
        # Free tier: the first mock is free (until they've started any). Pro and
        # explicit enrollments unlock the rest.
        unlocked = student.is_pro or mock.id in enrolled_ids or not has_any_session
        (to_sit if unlocked else locked).append(mock)

    return render(request, "portal/dashboard.html", {
        "student": student,
        "to_sit": to_sit,
        "in_progress": in_progress,
        "done": done,
        "locked": locked,
        "is_pro": student.is_pro,
        "first_is_free": not has_any_session and not student.is_pro,
        "pro_price": getattr(settings, "PRO_PRICE", ""),
        "upgrade_url": getattr(settings, "PRO_UPGRADE_URL", ""),
    })


def _can_start(student, mock):
    """Whether the student may begin this mock: Pro, explicitly enrolled, already
    started it, or it's their first (free) mock."""
    if student.is_pro:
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
        # Locked — needs Pro. Back to the dashboard (which shows the upgrade CTA).
        return redirect("exams:dashboard")

    session = ExamSession.objects.filter(student=student, mock_exam=mock).first()
    if session and session.status == ExamSession.Status.COMPLETED:
        # Already sat — one sitting per mock. Back to the dashboard.
        return redirect("exams:dashboard")
    if session is None:
        session = ExamSession.objects.create(student=student, mock_exam=mock)

    # Hand ownership of this session to the browser, exactly like the coded flow,
    # then drop into the shared Listening -> Reading -> Writing chain.
    request.session[SESSION_KEY] = session.id
    return redirect("exams:listening", session_id=session.id)


@login_required
def speaking(request):
    """Book a Speaking slot (Pro), and see your booking + band once graded."""
    student = _student_for(request)
    if student is None:
        return redirect("admin:index")

    error = ""
    if request.method == "POST":
        if not student.is_pro:
            error = "Speaking practice is a Pro feature."
        else:
            slot = SpeakingSlot.objects.filter(
                pk=request.POST.get("slot_id"), is_active=True
            ).first()
            if slot is None:
                error = "That slot is no longer available."
            elif slot.is_full:
                error = "That slot just filled up — please pick another."
            elif SpeakingBooking.objects.filter(slot=slot, student=student).exists():
                error = "You've already booked that slot."
            else:
                SpeakingBooking.objects.create(slot=slot, student=student)
                return redirect("exams:speaking")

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
        "is_pro": student.is_pro,
        "slots": slots,
        "my_bookings": my_bookings,
        "error": error,
        "pro_price": getattr(settings, "PRO_PRICE", ""),
        "upgrade_url": getattr(settings, "PRO_UPGRADE_URL", ""),
    })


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
                # Keep them logged in after the password hash changes.
                update_session_auth_hash(request, request.user)
                msg = "Password changed."

    return render(request, "portal/profile.html", {
        "student": student, "msg": msg, "error": error,
    })


@login_required
def result(request, session_id):
    student = _student_for(request)
    session = get_object_or_404(
        ExamSession.objects.select_related("mock_exam"), pk=session_id
    )
    if session.student_id != (student.id if student else None):
        return redirect("exams:dashboard")
    if not session.results_published:
        return render(request, "portal/result_pending.html", {"session": session})

    skills = [
        ("Listening", session.listening_band),
        ("Reading", session.reading_band),
        ("Writing", session.writing_band),
        ("Speaking", None if session.speaking_band is None else float(session.speaking_band)),
    ]
    return render(request, "portal/result.html", {
        "session": session,
        "skills": [(name, bands.fmt(b) if b is not None else "—") for name, b in skills],
        "overall": bands.fmt(session.overall_band) if session.overall_band is not None else "—",
    })
