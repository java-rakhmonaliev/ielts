"""
Student-facing exam flow: home (exam code) -> pre-test (name + consent) ->
Listening -> Reading -> Writing -> Done. Results are stored server-side and
never shown to the student.

Session ownership: when a student starts, the new ExamSession id is stashed in
their Django session. Every subsequent page/endpoint checks that the requested
session_id matches, so exam sessions can't be enumerated to read someone else's
work.
"""

import json

from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from listening.services.html_generator import generate_html as generate_listening
from reading.services.html_generator import generate_html as generate_reading

from . import briefings
from .models import ExamSession, ListeningResult, MockExam, ReadingResult, Student, WritingResult
from .services.scoring import score_answers, word_count

SESSION_KEY = "exam_session_id"
MOCK_EXAM_KEY = "mock_exam_id"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _owned_session(request, session_id):
    """Return the ExamSession iff the current browser owns it, else 404."""
    if request.session.get(SESSION_KEY) != session_id:
        raise Http404
    try:
        return ExamSession.objects.select_related("mock_exam", "student").get(pk=session_id)
    except ExamSession.DoesNotExist:
        raise Http404


def _session_ctx(request, session, part):
    return {
        "sessionId": session.id,
        "studentName": session.student.full_name,
        "submitUrl": reverse("exams:submit", args=[part]),
        # get_token() both returns the token and ensures the csrftoken cookie is
        # set, so the page's fetch POST passes CSRF validation.
        "csrfToken": get_token(request),
        "showResults": False,
    }


# ---------------------------------------------------------------------------
# Phase 3 — Home
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "POST"])
def home(request):
    error = ""
    if request.method == "POST":
        code = (request.POST.get("exam_code") or "").strip()
        exam = MockExam.objects.filter(is_active=True, password=code).first() if code else None
        if exam:
            request.session[MOCK_EXAM_KEY] = exam.id
            return redirect("exams:start")
        error = "That exam code wasn't recognised. Check it and try again."
    return render(request, "exam/home.html", {"error": error})


# ---------------------------------------------------------------------------
# Phase 4 — Pre-test
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "POST"])
def start(request):
    exam_id = request.session.get(MOCK_EXAM_KEY)
    exam = MockExam.objects.filter(pk=exam_id, is_active=True).first() if exam_id else None
    if not exam:
        return redirect("exams:home")

    error = ""
    if request.method == "POST":
        full_name = (request.POST.get("full_name") or "").strip()
        consent = request.POST.get("consent") == "on"
        if not full_name:
            error = "Please enter your full name."
        elif not consent:
            error = "Please confirm you understand this is a timed test."
        else:
            student = Student.objects.create(full_name=full_name)
            session = ExamSession.objects.create(student=student, mock_exam=exam)
            request.session[SESSION_KEY] = session.id
            return redirect("exams:brief", session_id=session.id, part="listening")

    return render(request, "exam/pretest.html", {"exam": exam, "error": error})


# ---------------------------------------------------------------------------
# Briefing — the instructions screen shown before each skill
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "POST"])
def brief(request, session_id, part):
    """Explainer video plus the rules for `part`. POST (the "I confirm" button)
    moves on to the skill itself."""
    session = _owned_session(request, session_id)
    if part not in briefings.BRIEFINGS:
        raise Http404
    if request.method == "POST":
        return redirect(f"exams:{part}", session_id=session.id)

    current = briefings.ORDER.index(part)
    steps = [
        {
            "skill": briefings.BRIEFINGS[name]["skill"],
            "state": "done" if i < current else ("now" if i == current else "locked"),
        }
        for i, name in enumerate(briefings.ORDER)
    ]
    return render(request, "exam/brief.html", {
        "session": session,
        "brief": briefings.get(part),
        "steps": steps,
    })


# ---------------------------------------------------------------------------
# Phase 6 — Serving each part in session mode
# ---------------------------------------------------------------------------
def listening(request, session_id):
    session = _owned_session(request, session_id)
    if hasattr(session, "listening_result"):
        return redirect("exams:brief", session_id=session.id, part="reading")
    html = generate_listening(
        session.mock_exam.listening_test,
        session=_session_ctx(request, session, "listening"),
        request=request,
    )
    return HttpResponse(html)


def reading(request, session_id):
    session = _owned_session(request, session_id)
    if hasattr(session, "reading_result"):
        return redirect("exams:brief", session_id=session.id, part="writing")
    html = generate_reading(
        session.mock_exam.reading_test,
        session=_session_ctx(request, session, "reading"),
        request=request,
    )
    return HttpResponse(html)


def writing(request, session_id):
    session = _owned_session(request, session_id)
    if hasattr(session, "writing_result"):
        return redirect("exams:done", session_id=session.id)
    prompt = session.mock_exam.writing_prompt
    return render(request, "exam/writing.html", {
        "session": session,
        "prompt": prompt,
        "submit_url": reverse("exams:submit", args=["writing"]),
        "csrf_token": get_token(request),
        "duration_minutes": 60,
    })


def done(request, session_id):
    session = _owned_session(request, session_id)
    return render(request, "exam/done.html", {"session": session})


# ---------------------------------------------------------------------------
# Phase 6 — Submit endpoint
# ---------------------------------------------------------------------------
@require_http_methods(["POST"])
def submit(request, part):
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON."}, status=400)

    session_id = payload.get("session_id")
    if not isinstance(session_id, int):
        return JsonResponse({"error": "Missing session_id."}, status=400)
    # Ownership check — same rule as the pages.
    if request.session.get(SESSION_KEY) != session_id:
        return JsonResponse({"error": "Session not found."}, status=404)
    try:
        session = ExamSession.objects.select_related("mock_exam").get(pk=session_id)
    except ExamSession.DoesNotExist:
        return JsonResponse({"error": "Session not found."}, status=404)

    if part == "listening":
        return _submit_scored(session, payload, "listening")
    if part == "reading":
        return _submit_scored(session, payload, "reading")
    if part == "writing":
        return _submit_writing(session, payload)
    return JsonResponse({"error": "Unknown part."}, status=400)


def _submit_scored(session, payload, part):
    answers = payload.get("answers") or {}
    tab_switches = int(payload.get("tab_switches") or 0)
    if part == "listening":
        test = session.mock_exam.listening_test
        score, _ = score_answers(test.extracted_data, answers)
        ListeningResult.objects.update_or_create(
            session=session,
            defaults={"score": score, "answers": answers, "tab_switches": tab_switches},
        )
        return JsonResponse({"next": reverse("exams:brief", args=[session.id, "reading"])})
    else:
        test = session.mock_exam.reading_test
        score, _ = score_answers(test.extracted_data, answers)
        ReadingResult.objects.update_or_create(
            session=session,
            defaults={"score": score, "answers": answers, "tab_switches": tab_switches},
        )
        return JsonResponse({"next": reverse("exams:brief", args=[session.id, "writing"])})


def _submit_writing(session, payload):
    t1 = payload.get("task1_text") or ""
    t2 = payload.get("task2_text") or ""
    WritingResult.objects.update_or_create(
        session=session,
        defaults={
            "task1_text": t1,
            "task2_text": t2,
            # Recomputed server-side, not trusting the browser's numbers.
            "task1_word_count": word_count(t1),
            "task2_word_count": word_count(t2),
            "tab_switches": int(payload.get("tab_switches") or 0),
        },
    )
    session.status = ExamSession.Status.COMPLETED
    session.completed_at = timezone.now()
    session.save(update_fields=["status", "completed_at"])
    return JsonResponse({"next": reverse("exams:done", args=[session.id])})
