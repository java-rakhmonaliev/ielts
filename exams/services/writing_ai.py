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


def _user_prompt(writing):
    prompt = getattr(writing.session.mock_exam, "writing_prompt", None)
    t1q = (getattr(prompt, "task1_question", "") or "").strip()
    t2q = (getattr(prompt, "task2_question", "") or "").strip()
    return (
        f"TASK 1 QUESTION:\n{t1q}\n\n"
        f"CANDIDATE'S TASK 1 ({writing.task1_word_count} words):\n{writing.task1_text or '(no response)'}\n\n"
        f"TASK 2 QUESTION:\n{t2q}\n\n"
        f"CANDIDATE'S TASK 2 ({writing.task2_word_count} words):\n{writing.task2_text or '(no response)'}\n\n"
        "Assess both tasks and return the JSON."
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
    raw = _call_model(SYSTEM, _user_prompt(writing))
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        raise WritingAIError("The model did not return JSON.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise WritingAIError(f"Could not parse the model's JSON: {exc}")

    writing.ai_task1_band = _band(data.get("task1_band"))
    writing.ai_task2_band = _band(data.get("task2_band"))
    writing.ai_feedback = _format_feedback(data)
    writing.ai_assessed_at = timezone.now()
    writing.save(update_fields=["ai_task1_band", "ai_task2_band", "ai_feedback", "ai_assessed_at"])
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
            assess_writing(WritingResult.objects.get(pk=writing_id))
        except Exception:
            pass
        finally:
            connections.close_all()

    threading.Thread(target=_target, daemon=True).start()
