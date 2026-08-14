"""
AI assessment of an IELTS Writing submission.

Sends the two tasks to Claude with the public band descriptors and gets back a
proposed band for each plus written feedback. This is only a SUGGESTION for the
examiner — it is never shown to the student and never publishes a result. The
examiner reads the analysis, then decides the real bands and presses Publish.

The model call is isolated in `_call_model` so tests can stub it without the
Anthropic SDK or an API key.
"""

import json
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone


class WritingAIError(Exception):
    pass


SYSTEM = (
    "You are a certified IELTS Writing examiner. Assess the candidate's Task 1 "
    "and Task 2 strictly against the public IELTS band descriptors — Task "
    "Achievement/Response, Coherence and Cohesion, Lexical Resource, and "
    "Grammatical Range and Accuracy. Give each task a band from 0 to 9 in whole "
    "or half steps. Be fair but rigorous, and note under-length responses (Task "
    "1 under 150 words, Task 2 under 250) as the descriptors require.\n\n"
    "Respond with ONLY a JSON object, no prose around it, in exactly this shape:\n"
    '{"task1_band": <number>, "task2_band": <number>, '
    '"task1_feedback": "<2-4 sentences citing the criteria>", '
    '"task2_feedback": "<2-4 sentences citing the criteria>", '
    '"summary": "<1-2 sentence overall note for the examiner>"}'
)


def _user_prompt_from_texts(t1q, t2q, t1, t2, w1, w2):
    return (
        f"TASK 1 QUESTION:\n{(t1q or '').strip()}\n\n"
        f"CANDIDATE'S TASK 1 ({w1} words):\n{t1 or '(no response)'}\n\n"
        f"TASK 2 QUESTION:\n{(t2q or '').strip()}\n\n"
        f"CANDIDATE'S TASK 2 ({w2} words):\n{t2 or '(no response)'}\n\n"
        "Assess both tasks and return the JSON."
    )


def assess_texts(t1q, t2q, t1, t2, w1, w2):
    """Core assessment from raw inputs. Returns (task1_band, task2_band, feedback)
    — the first two are Decimals or None. Raises WritingAIError."""
    raw = _call_model(SYSTEM, _user_prompt_from_texts(t1q, t2q, t1, t2, w1, w2))
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        raise WritingAIError("The model did not return JSON.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise WritingAIError(f"Could not parse the model's JSON: {exc}")
    return _band(data.get("task1_band")), _band(data.get("task2_band")), _format_feedback(data)


def _user_prompt(writing):
    prompt = getattr(writing.session.mock_exam, "writing_prompt", None)
    return _user_prompt_from_texts(
        getattr(prompt, "task1_question", ""), getattr(prompt, "task2_question", ""),
        writing.task1_text, writing.task2_text,
        writing.task1_word_count, writing.task2_word_count,
    )


def _call_model(system, user_text):
    api_key = getattr(settings, "ANTHROPIC_API_KEY", "")
    if not api_key:
        raise WritingAIError("ANTHROPIC_API_KEY is not set — add it to the environment.")
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=120.0, max_retries=1)
    message = client.messages.create(
        model=settings.CLAUDE_MODEL,
        max_tokens=2000,
        system=system,
        messages=[{"role": "user", "content": user_text}],
    )
    return "".join(getattr(b, "text", "") for b in message.content if getattr(b, "type", "") == "text")


def _band(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _auto_accept_if_self_serve(writing):
    """On a self-serve online mock there's no instructor to accept the AI bands —
    the AI band IS the band. Copy the AI suggestion into the real Task 1/2 bands
    so the result shows immediately. Supervised sittings (the /exam flow) keep it
    as a suggestion: the instructor reviews and presses 'Accept AI bands'.

    Returns the extra field names written (so callers extend their update_fields)."""
    if writing.session.sitting_id is not None:
        return []
    written = []
    if writing.ai_task1_band is not None:
        writing.task1_band = writing.ai_task1_band
        written.append("task1_band")
    if writing.ai_task2_band is not None:
        writing.task2_band = writing.ai_task2_band
        written.append("task2_band")
    return written


def _format_feedback(data):
    parts = []
    if data.get("summary"):
        parts.append(str(data["summary"]).strip())
    if data.get("task1_feedback"):
        parts.append("Task 1 — " + str(data["task1_feedback"]).strip())
    if data.get("task2_feedback"):
        parts.append("Task 2 — " + str(data["task2_feedback"]).strip())
    return "\n\n".join(parts)


def assess_writing(writing):
    """Run the assessment and store the suggestion on the WritingResult. Returns
    the updated instance. Raises WritingAIError on a missing key or bad output."""
    prompt = getattr(writing.session.mock_exam, "writing_prompt", None)
    b1, b2, feedback = assess_texts(
        getattr(prompt, "task1_question", ""), getattr(prompt, "task2_question", ""),
        writing.task1_text, writing.task2_text,
        writing.task1_word_count, writing.task2_word_count,
    )
    writing.ai_task1_band = b1
    writing.ai_task2_band = b2
    writing.ai_feedback = feedback
    writing.ai_assessed_at = timezone.now()
    fields = ["ai_task1_band", "ai_task2_band", "ai_feedback", "ai_assessed_at"]
    fields += _auto_accept_if_self_serve(writing)
    writing.save(update_fields=fields)
    return writing


def writing_band(task1_band, task2_band):
    """Combined writing band (Task 2 counts double), from the two task bands."""
    from . import bands
    return bands.writing_band(task1_band, task2_band)


def _task1_image_bytes(prompt):
    field = getattr(prompt, "task1_image", None)
    if not field:
        return None
    try:
        import mimetypes
        field.open("rb")
        data = field.read()
        field.close()
        return (data, mimetypes.guess_type(field.name)[0] or "image/png")
    except Exception:
        return None


def structured_assess(writing):
    """Run the structured examiner (Claude) on both tasks and store the full
    per-criterion analysis on the WritingResult, plus the band suggestions and a
    short feedback note. Best effort — leaves fields unset if the examiner is down."""
    from . import writing_examiner as examiner
    prompt = getattr(writing.session.mock_exam, "writing_prompt", None)
    detail, b1, b2 = {}, None, None
    try:
        if (writing.task1_text or "").strip():
            m1 = examiner.mark_essay(
                "task1_academic", getattr(prompt, "task1_question", ""),
                writing.task1_text, writing.task1_word_count,
                image=_task1_image_bytes(prompt), provider="claude")
            detail["task1"] = m1
            b1 = m1["overall_band"]
        if (writing.task2_text or "").strip():
            m2 = examiner.mark_essay(
                "task2", getattr(prompt, "task2_question", ""),
                writing.task2_text, writing.task2_word_count, provider="claude")
            detail["task2"] = m2
            b2 = m2["overall_band"]
    except (examiner.ExaminerUnavailable, examiner.ExaminerNotConfigured):
        # Fall back to the lightweight text assessment so the examiner still
        # gets a suggestion.
        try:
            return assess_writing(writing)
        except WritingAIError:
            return writing
    writing.ai_detail = detail
    if b1 is not None:
        writing.ai_task1_band = _band(b1)
    if b2 is not None:
        writing.ai_task2_band = _band(b2)
    notes = [detail.get("task1", {}).get("examiner_note", ""),
             detail.get("task2", {}).get("examiner_note", "")]
    writing.ai_feedback = "\n\n".join(n for n in notes if n)
    writing.ai_assessed_at = timezone.now()
    fields = ["ai_detail", "ai_task1_band", "ai_task2_band", "ai_feedback", "ai_assessed_at"]
    fields += _auto_accept_if_self_serve(writing)
    writing.save(update_fields=fields)
    return writing


def assess_writing_async(writing_id):
    """Fire-and-forget assessment in a background thread, so a student's final
    submission is never blocked on the model call. Best-effort: any failure is
    swallowed (the examiner can still mark by hand, or re-run the batch command).
    Gunicorn runs gthread workers, so a daemon thread here is fine."""
    import threading

    from django.db import connections

    def _target():
        try:
            from ..models import WritingResult
            structured_assess(WritingResult.objects.get(pk=writing_id))
        except Exception:
            pass
        finally:
            connections.close_all()

    threading.Thread(target=_target, daemon=True).start()
