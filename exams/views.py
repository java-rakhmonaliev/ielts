"""
Student-facing exam flow: home (exam code) -> pre-test (name + consent) ->
Listening -> Reading -> Writing -> Done. Results are stored server-side and
never shown to the student.

Session ownership: when a student starts, the new ExamSession id is stashed in
their Django session. Every subsequent page/endpoint checks that the requested
session_id matches, so exam sessions can't be enumerated to read someone else's
work.
"""

import copy
import json

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from listening.services.html_generator import generate_html as generate_listening
from reading.services.html_generator import generate_html as generate_reading

from .models import (
    ExamSession,
    ListeningResult,
    MockExam,
    PracticeAttempt,
    PracticeDrill,
    ReadingResult,
    Sitting,
    Student,
    WritingResult,
)
from .services.answer_sheet import build_answer_sheet
from .services.scoring import block_question_numbers, score_answers, word_count

SESSION_KEY = "exam_session_id"
SITTING_KEY = "sitting_id"
MOCK_KEY = "exam_mock_id"

PRACTICE_DRILL_KEY = "practice_drill_id"
PRACTICE_NAME_KEY = "practice_student_name"
PRACTICE_ATTEMPT_KEY = "practice_attempt_id"


def _owned_session(request, session_id):
    """Return the ExamSession iff the current browser owns it, else 404."""
    if request.session.get(SESSION_KEY) != session_id:
        raise Http404
    try:
        return ExamSession.objects.select_related("mock_exam", "student", "sitting").get(pk=session_id)
    except ExamSession.DoesNotExist:
        raise Http404


def _no_store(response):
    """Stop the browser serving an exam page from its back/forward cache.

    Without this, pressing Back after submitting Listening re-displays the
    finished paper straight from cache — the server-side redirects below never
    run, so the candidate can sit there with a live-looking test. no-store also
    disables the bfcache, which is what makes Back actually re-request the URL
    and land on the redirect.
    """
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


def _session_lobby_target(session):
    """Return the lobby controller (Sitting or MockExam) if this session came
    through the classroom /exam/ code gate, else None (self-serve portal)."""
    if session.sitting_id and session.sitting.wait_for_teacher:
        return session.sitting
    if session.student.user_id is None and session.mock_exam.wait_for_teacher:
        return session.mock_exam
    return None


def _session_is_waiting(session):
    target = _session_lobby_target(session)
    return bool(target and target.is_waiting)


def _lobby_joined_count(session):
    if session.sitting_id:
        return session.sitting.sessions.count()
    return session.mock_exam.sessions.filter(
        sitting__isnull=True,
        student__user__isnull=True,
        status=ExamSession.Status.IN_PROGRESS,
    ).count()


def _session_ctx(request, session, part):
    ctx = {
        "sessionId": session.id,
        "studentName": session.student.full_name,
        "submitUrl": reverse("exams:submit", args=[part]),
        "csrfToken": get_token(request),
        "showResults": False,
    }
    if part == "listening":
        target = _session_lobby_target(session)
        if target is not None:
            label = getattr(target, "name", None) or target.title
            ctx.update({
                "teacherControlled": True,
                "waitForTeacher": bool(target.is_waiting),
                "sittingName": label,
                "waitingStatusUrl": reverse("exams:waiting_status", args=[session.id]),
                "joinedCount": _lobby_joined_count(session),
            })
    return ctx


@require_http_methods(["GET", "POST"])
def home(request):
    """Supervised school entry: a class types the code of their Sitting."""
    error = ""
    if request.method == "POST":
        code = (request.POST.get("exam_code") or "").strip()
        sittings = (
            list(Sitting.objects.filter(is_active=True, code__iexact=code).select_related("mock_exam")[:2])
            if code else []
        )
        if len(sittings) == 1:
            request.session[SITTING_KEY] = sittings[0].id
            request.session.pop(MOCK_KEY, None)
            return redirect("exams:start")
        # A mock with a password is meant to be entered on /exam by that code —
        # independently of whether it's also published to the self-serve dashboard.
        mocks = (
            list(MockExam.objects.filter(is_active=True, password__iexact=code).exclude(password="")[:2])
            if code else []
        )
        if len(mocks) == 1:
            request.session[MOCK_KEY] = mocks[0].id
            request.session.pop(SITTING_KEY, None)
            return redirect("exams:start")
        error = "That exam code wasn't recognised. Check it and try again."
    return render(request, "exam/home.html", {"error": error})


@require_http_methods(["GET", "POST"])
def start(request):
    sitting_id = request.session.get(SITTING_KEY)
    sitting = (
        Sitting.objects.filter(pk=sitting_id, is_active=True).select_related("mock_exam").first()
        if sitting_id else None
    )
    if sitting:
        exam = sitting.mock_exam
    else:
        mock_id = request.session.get(MOCK_KEY)
        exam = MockExam.objects.filter(pk=mock_id, is_active=True).first() if mock_id else None
    if exam is None:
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
            session = ExamSession.objects.create(
                student=student, mock_exam=exam, sitting=sitting
            )
            request.session[SESSION_KEY] = session.id
            request.session.pop(SITTING_KEY, None)
            request.session.pop(MOCK_KEY, None)
            return redirect("exams:listening", session_id=session.id)

    return render(request, "exam/pretest.html", {"exam": exam, "sitting": sitting, "error": error})


def waiting(request, session_id):
    session = _owned_session(request, session_id)
    return redirect("exams:listening", session_id=session.id)


def waiting_status(request, session_id):
    session = _owned_session(request, session_id)
    started = not _session_is_waiting(session)
    return _no_store(JsonResponse({
        "started": started,
        "next": reverse("exams:listening", args=[session.id]),
        "joined_count": _lobby_joined_count(session),
    }))


def listening(request, session_id):
    session = _owned_session(request, session_id)
    if hasattr(session, "listening_result"):
        return redirect("exams:reading", session_id=session.id)
    html = generate_listening(
        session.mock_exam.listening_test,
        session=_session_ctx(request, session, "listening"),
        request=request,
    )
    return _no_store(HttpResponse(html))


def reading(request, session_id):
    session = _owned_session(request, session_id)
    if _session_is_waiting(session):
        return redirect("exams:listening", session_id=session.id)
    if hasattr(session, "reading_result"):
        nxt = "exams:writing" if session.mock_exam.has_writing else "exams:done"
        return redirect(nxt, session_id=session.id)
    html = generate_reading(
        session.mock_exam.reading_test,
        session=_session_ctx(request, session, "reading"),
        request=request,
    )
    return _no_store(HttpResponse(html))


def writing(request, session_id):
    session = _owned_session(request, session_id)
    if _session_is_waiting(session):
        return redirect("exams:listening", session_id=session.id)
    if not session.mock_exam.has_writing or hasattr(session, "writing_result"):
        return redirect("exams:done", session_id=session.id)
    prompt = session.mock_exam.writing_prompt
    tpl = "exam/cefr_writing.html" if session.is_cefr else "exam/writing.html"
    return _no_store(render(request, tpl, {
        "session": session,
        "prompt": prompt,
        "submit_url": reverse("exams:submit", args=["writing"]),
        "csrf_token": get_token(request),
        "duration_minutes": 60,
    }))


def done(request, session_id):
    session = _owned_session(request, session_id)
    if request.user.is_authenticated and session.sitting_id is None and session.results_published:
        return redirect("exams:result", session_id=session.id)
    return render(request, "exam/done.html", {"session": session})


@require_http_methods(["POST"])
def submit(request, part):
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON."}, status=400)

    session_id = payload.get("session_id")
    if not isinstance(session_id, int):
        return JsonResponse({"error": "Missing session_id."}, status=400)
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
        return JsonResponse({"next": reverse("exams:reading", args=[session.id])})
    else:
        test = session.mock_exam.reading_test
        score, _ = score_answers(test.extracted_data, answers)
        ReadingResult.objects.update_or_create(
            session=session,
            defaults={"score": score, "answers": answers, "tab_switches": tab_switches},
        )
        if session.mock_exam.has_writing:
            return JsonResponse({"next": reverse("exams:writing", args=[session.id])})
        _complete_session(session)
        return JsonResponse({"next": reverse("exams:done", args=[session.id])})


def _complete_session(session):
    """Mark a session finished; self-serve (unsupervised) results publish at once."""
    session.status = ExamSession.Status.COMPLETED
    session.completed_at = timezone.now()
    fields = ["status", "completed_at"]
    if session.sitting_id is None:
        session.results_published = True
        fields.append("results_published")
    session.save(update_fields=fields)


def _submit_writing(session, payload):
    t1 = payload.get("task1_text") or ""
    t2 = payload.get("task2_text") or ""
    writing, _ = WritingResult.objects.update_or_create(
        session=session,
        defaults={
            "task1_text": t1,
            "task2_text": t2,
            "task1_word_count": word_count(t1),
            "task2_word_count": word_count(t2),
            "tab_switches": int(payload.get("tab_switches") or 0),
        },
    )
    _complete_session(session)

    if getattr(settings, "ANTHROPIC_API_KEY", "") and (t1 or t2):
        from .services.writing_ai import assess_writing_async
        assess_writing_async(writing.id)

    return JsonResponse({"next": reverse("exams:done", args=[session.id])})


def _active_drill(slug):
    try:
        return PracticeDrill.objects.select_related(
            "listening_test", "reading_test"
        ).get(slug=slug, is_active=True)
    except PracticeDrill.DoesNotExist:
        raise Http404


def _drill_is_listening(drill):
    return drill.skill == PracticeDrill.Skill.LISTENING


def _drill_included_parts(drill):
    """The part/section numbers the drill limits itself to, as ints. Empty means
    the whole test."""
    out = []
    for value in drill.include_parts or []:
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


def _drill_page_data(drill):
    """(extracted_data limited to the drill's parts, question numbers in scope).

    The page is served only the selected parts so the student sees exactly the
    drill, not the whole paper. Scoring is done against the test's real data
    limited to these numbers, so a partial drill is marked out of its own total.
    """
    test = drill.source_test
    data = copy.deepcopy(test.extracted_data or {})
    container_key = "parts" if _drill_is_listening(drill) else "sections"
    number_key = "part_number" if _drill_is_listening(drill) else "section_number"

    containers = data.get(container_key) or []
    included = _drill_included_parts(drill)
    if included:
        containers = [c for c in containers if int(c.get(number_key, -1)) in included]
        data[container_key] = containers

    nums = sorted({
        n
        for c in containers
        for block in (c.get("blocks") or [])
        for n in block_question_numbers(block)
    })
    return data, nums


def _drill_scope_label(drill):
    """A human label for what the drill covers, e.g. 'Listening · Part 3'."""
    skill = drill.get_skill_display()
    parts = _drill_included_parts(drill)
    if not parts:
        return f"{skill} · full test"
    unit = "Part" if _drill_is_listening(drill) else "Section"
    unit += "s" if len(parts) > 1 else ""
    return f"{skill} · {unit} {', '.join(str(p) for p in parts)}"


@require_http_methods(["GET", "POST"])
def practice(request, slug):
    """Landing page: the student enters their name (and the password, if the
    drill has one), then starts the drill."""
    drill = _active_drill(slug)
    error = ""
    if request.method == "POST":
        name = (request.POST.get("full_name") or "").strip()
        password = (request.POST.get("password") or "").strip()
        if drill.password and password != drill.password:
            error = "That password wasn't recognised."
        elif not name:
            error = "Please enter your name."
        else:
            request.session[PRACTICE_DRILL_KEY] = drill.id
            request.session[PRACTICE_NAME_KEY] = name
            request.session.pop(PRACTICE_ATTEMPT_KEY, None)
            return redirect("exams:practice_take", slug=slug)
    return render(request, "exam/practice_landing.html", {
        "drill": drill,
        "error": error,
        "scope_label": _drill_scope_label(drill),
    })


def practice_take(request, slug):
    """Serve the drill itself, in session mode with the score shown on finish."""
    drill = _active_drill(slug)
    if request.session.get(PRACTICE_DRILL_KEY) != drill.id:
        return redirect("exams:practice", slug=slug)

    data, nums = _drill_page_data(drill)
    if not nums:
        raise Http404("This drill has no questions to sit — check its parts.")

    session_ctx = {
        "sessionId": drill.id,
        "studentName": request.session.get(PRACTICE_NAME_KEY, ""),
        "submitUrl": reverse("exams:practice_submit", args=[slug]),
        "csrfToken": get_token(request),
        "showResults": False,
        "practice": True,
    }
    generate = generate_listening if _drill_is_listening(drill) else generate_reading
    test = drill.listening_test if _drill_is_listening(drill) else drill.reading_test
    html = generate(test, session=session_ctx, extracted_data=data, request=request)
    return _no_store(HttpResponse(html))


@require_http_methods(["POST"])
def practice_submit(request, slug):
    drill = _active_drill(slug)
    if request.session.get(PRACTICE_DRILL_KEY) != drill.id:
        return JsonResponse({"error": "Session not found."}, status=404)
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON."}, status=400)

    answers = payload.get("answers") or {}
    tab_switches = int(payload.get("tab_switches") or 0)
    _, nums = _drill_page_data(drill)
    score, total = score_answers(
        drill.source_test.extracted_data, answers, include_nums=nums
    )
    attempt = PracticeAttempt.objects.create(
        drill=drill,
        student_name=request.session.get(PRACTICE_NAME_KEY, ""),
        score=score,
        total=total,
        answers=answers,
        tab_switches=tab_switches,
    )
    request.session[PRACTICE_ATTEMPT_KEY] = attempt.id
    return JsonResponse({"next": reverse("exams:practice_results", args=[slug])})


def practice_results(request, slug):
    drill = _active_drill(slug)
    attempt_id = request.session.get(PRACTICE_ATTEMPT_KEY)
    attempt = (
        PracticeAttempt.objects.filter(pk=attempt_id, drill=drill).first()
        if attempt_id else None
    )
    if not attempt:
        return redirect("exams:practice", slug=slug)

    _, nums = _drill_page_data(drill)
    rows = build_answer_sheet(drill.source_test.extracted_data, attempt.answers, include_nums=nums)
    pct = round(100 * attempt.score / attempt.total) if attempt.total else 0
    return _no_store(render(request, "exam/practice_results.html", {
        "drill": drill,
        "attempt": attempt,
        "rows": rows,
        "pct": pct,
        "scope_label": _drill_scope_label(drill),
        "retry_url": reverse("exams:practice", args=[slug]),
    }))
