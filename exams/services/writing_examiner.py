"""Gemini-backed IELTS examiner: structured marking and Band-7 rewriting.

Adapted from the instructor's own examiner project for the practice-writing flow.
The single network call is isolated in `_generate` so tests can stub it.
"""

import logging
import math
import random
import threading
import time

from django.conf import settings
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# One process-wide gate on concurrent examiner calls. Sized from settings on
# first use (not import) so tests/env overrides are honoured. A burst of 40
# background markings queues here instead of hammering the model API at once.
_gate_lock = threading.Lock()
_gate = None


def _concurrency_gate():
    global _gate
    if _gate is None:
        with _gate_lock:
            if _gate is None:
                _gate = threading.BoundedSemaphore(
                    max(1, int(getattr(settings, "WRITING_MAX_CONCURRENCY", 6)))
                )
    return _gate


class ExaminerNotConfigured(Exception):
    pass


class ExaminerUnavailable(Exception):
    """Every configured model failed. str() is safe to show to the user."""


class Issue(BaseModel):
    quote: str = Field(description="Exact short excerpt from the candidate's text")
    problem: str = Field(description="What is wrong with it, in examiner terms")
    fix: str = Field(description="A corrected or stronger version of the excerpt")


class Criterion(BaseModel):
    name: str
    band: float = Field(description="Band score 1.0-9.0 in 0.5 steps")
    summary: str = Field(description="2-3 sentence examiner judgement for this criterion")
    strengths: list[str]
    issues: list[Issue]


class MarkingResult(BaseModel):
    criteria: list[Criterion] = Field(description="Exactly 4, in the official order")
    examiner_note: str = Field(
        description="3-4 sentence overall comment: the single biggest thing holding "
        "the score down and what to prioritise"
    )


class Change(BaseModel):
    aspect: str = Field(description="Which criterion this change serves")
    before: str = Field(description="Original wording")
    after: str = Field(description="Improved wording")
    why: str = Field(description="One sentence on why this lifts the band")


class Rewrite(BaseModel):
    improved_essay: str
    changes: list[Change] = Field(description="The 5-8 most instructive changes")


TASK_LABELS = {
    "task1_academic": "Writing Task 1 (Academic): describe visual information "
                      "(graph/table/chart/diagram) in at least 150 words",
    "task2": "Writing Task 2: a discursive essay in at least 250 words",
}
MINIMUM_WORDS = {"task1_academic": 150, "task2": 250}
CRITERIA_TAIL = ["Coherence and Cohesion", "Lexical Resource", "Grammatical Range and Accuracy"]


def _first_criterion(task_type):
    return "Task Response" if task_type == "task2" else "Task Achievement"


def ielts_round(mean):
    """Official IELTS rounding: nearest half band, .25 and .75 round up."""
    return math.floor(mean * 2 + 0.5) / 2


MARKING_SYSTEM = """\
You are a senior IELTS writing examiner with 15 years of marking experience. You mark
strictly and realistically, exactly as at a real test centre. Do not inflate scores to
be encouraging: most self-prepared candidates score between 5.0 and 6.5, and a genuine
7.0 is uncommon. Anchor every judgement in the official public band descriptors:

- {first_criterion}: how fully the task is addressed; position clarity; development and
  support of ideas (Task 2) or accurate selection/comparison of key features (Task 1);
  appropriate tone/format. Under-length responses and memorised or off-topic material
  are penalised here.
- Coherence and Cohesion: logical organisation and progression; paragraphing; range and
  accuracy of cohesive devices and referencing; penalise mechanical or overused linkers.
- Lexical Resource: range and precision of vocabulary; collocation; less common items;
  penalise repetition, wrong word choice, spelling and word-formation errors.
- Grammatical Range and Accuracy: mix of simple and complex structures; proportion of
  error-free sentences; punctuation; how much errors impede communication.

Calibration anchors — place the script against these before settling on a band:
- 5.0: ideas thin, repetitive or partly off-task; mechanical linking; limited
  vocabulary with frequent wrong choices; errors common enough to strain the reader.
- 6.0: relevant but unevenly developed ideas; organisation visible but cohesion
  sometimes faulty or mechanical; adequate vocabulary with noticeable misuse; a mix
  of structures where errors rarely block meaning.
- 7.0: a clear position sustained throughout; logical progression with flexible,
  unobtrusive cohesion; some less common vocabulary used precisely; frequent
  error-free sentences and genuine structural variety.
- Give 8.0+ on a criterion only if you could quote nothing an examiner would
  hold against it.

Rules:
- Bands are whole or half numbers only (e.g. 6.0, 6.5).
- Use exactly these four criterion names, in this exact order: {first_criterion},
  Coherence and Cohesion, Lexical Resource, Grammatical Range and Accuracy.
- If the response is under the required minimum length, {first_criterion} cannot
  exceed 5.0 — say so in its summary.
- If the response ignores the question or is plainly memorised, {first_criterion}
  is at best 4.0.
- Every issue's "quote" must be copied verbatim from the candidate's text.
- Choose the 2-4 most band-limiting issues per criterion, not an exhaustive list.
- Write to the candidate in the second person, plain and direct, no hedging filler.
"""

REWRITE_SYSTEM = """\
You are an IELTS writing coach. Rewrite the candidate's response so it would score
Band 7.0 — not 8 or 9. A Band 7 response is clearly good but still human: a wide but
not flashy vocabulary, a mix of complex structures with the odd minor slip acceptable,
clear progression, a consistent position.

Rules:
- Keep the candidate's ideas, examples and stance. You are upgrading their essay,
  not writing your own.
- Fix every error the examiner quoted, and any grammar or spelling mistakes that
  would cost marks.
- If the task's visual is attached, every figure, trend and comparison in your
  version must match it — correct any data the candidate misread.
- Keep roughly the same length (never below the task minimum).
- Do not use memorised template phrases or inflated academic jargon.
- The "changes" list must pick the most instructive edits a learner can copy, with
  exact before/after wording from the two versions.
"""


def _essay_block(task_type, question, body, word_count, has_image=False):
    q = (question or "").strip() or "(not provided — infer the likely task from the response)"
    minimum = MINIMUM_WORDS[task_type]
    length = f"{word_count} (required minimum {minimum}"
    if word_count < minimum:
        length += " — UNDER LENGTH"
    length += ")"
    visual = ""
    if has_image:
        visual = ("THE VISUAL: attached as an image — check every figure, trend and "
                  "comparison the candidate reports against it; misread, invented or "
                  "cherry-picked data is a Task Achievement issue.\n")
    elif task_type == "task1_academic":
        visual = ("THE VISUAL: not provided — judge the data description on internal "
                  "consistency only and say you could not verify the figures.\n")
    return (
        f"TASK: {TASK_LABELS[task_type]}\n"
        f"QUESTION PROMPT: {q}\n"
        f"WORD COUNT: {length}\n"
        f"{visual}"
        f'CANDIDATE RESPONSE:\n"""\n{body}\n"""'
    )


def _strip_fences(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return text


def _generate(text, image, system, schema, temperature, check, provider):
    """Dispatch to the chosen backend. Isolated so tests can stub the call.

    Held behind the process-wide concurrency gate so a flood of simultaneous
    submissions can't open more than WRITING_MAX_CONCURRENCY model calls at once."""
    with _concurrency_gate():
        if provider == "claude":
            return _generate_claude(text, image, system, schema, temperature, check)
        return _generate_gemini(text, image, system, schema, temperature, check)


# ── Gemini backend ─────────────────────────────────────────────────────────
def _gemini_contents(text, image):
    from google.genai import types
    if image is None:
        return text
    data, mime = image
    return [types.Part.from_bytes(data=data, mime_type=mime), text]


def _generate_gemini(text, image, system, schema, temperature, check):
    from google import genai
    from google.genai import errors as genai_errors
    from google.genai import types
    if not settings.GEMINI_API_KEY:
        raise ExaminerNotConfigured("GEMINI_API_KEY is not set.")
    client = genai.Client(api_key=settings.GEMINI_API_KEY)
    contents = _gemini_contents(text, image)
    failures = []
    for model in settings.GEMINI_MODELS:
        try:
            response = client.models.generate_content(
                model=model, contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system, response_mime_type="application/json",
                    response_schema=schema, temperature=temperature,
                ),
            )
        except genai_errors.APIError as exc:
            if exc.code in (401, 403):
                raise ExaminerNotConfigured(f"Google rejected the GEMINI_API_KEY (HTTP {exc.code}).") from exc
            failures.append((model, exc.code))
            logger.warning("Gemini model %s failed (HTTP %s)", model, exc.code)
            continue
        try:
            result = response.parsed
        except Exception:
            result = None
        if result is None:
            try:
                result = schema.model_validate_json(_strip_fences(response.text))
            except Exception:
                result = None
        if result is None or not check(result):
            failures.append((model, "unusable output"))
            continue
        return result
    if failures and all(code == 429 for _, code in failures):
        raise ExaminerUnavailable("The writing examiner is over its quota right now — wait a minute and resubmit.")
    raise ExaminerUnavailable("Marking is temporarily unavailable. Please try again shortly.")


# ── Claude backend ─────────────────────────────────────────────────────────
# Statuses worth waiting out: 429 (rate limit), 529 (overloaded), and the
# transient 5xx family. A steady class-sized burst trips these first.
_CLAUDE_RETRY_STATUS = {429, 500, 502, 503, 529}
_CLAUDE_MAX_ATTEMPTS = 4


def _claude_create_with_backoff(client, system, content, temperature):
    """Call Claude, retrying rate-limit / overload responses with exponential
    backoff + jitter. Raises ExaminerUnavailable once retries are exhausted."""
    import anthropic
    last = None
    for attempt in range(_CLAUDE_MAX_ATTEMPTS):
        try:
            return client.messages.create(
                model=settings.CLAUDE_MODEL, max_tokens=4096, temperature=temperature,
                system=system, messages=[{"role": "user", "content": content}],
            )
        except anthropic.APIStatusError as exc:
            last = exc
            if exc.status_code in (401, 403):
                raise ExaminerNotConfigured(
                    f"Anthropic rejected the API key (HTTP {exc.status_code}).") from exc
            if exc.status_code not in _CLAUDE_RETRY_STATUS:
                break
        except (anthropic.APIConnectionError, anthropic.APITimeoutError) as exc:
            last = exc
        if attempt < _CLAUDE_MAX_ATTEMPTS - 1:
            # 1.5s, 3s, 6s (± up to 40% jitter) — spreads a synchronised burst.
            delay = 1.5 * (2 ** attempt)
            time.sleep(delay + random.uniform(0, delay * 0.4))
    logger.warning("Claude examiner call failed after %d attempts: %s", _CLAUDE_MAX_ATTEMPTS, last)
    raise ExaminerUnavailable(
        "The writing examiner is busy right now — wait a moment and try again.") from last


def _claude_content(text, image):
    if image is None:
        return text
    import base64
    data, mime = image
    return [
        {"type": "image", "source": {"type": "base64", "media_type": mime,
                                     "data": base64.standard_b64encode(data).decode()}},
        {"type": "text", "text": text},
    ]


def _generate_claude(text, image, system, schema, temperature, check):
    import json as _json
    import anthropic
    if not settings.ANTHROPIC_API_KEY:
        raise ExaminerNotConfigured("ANTHROPIC_API_KEY is not set.")
    # We do our own backoff below (retry on 429/overload), so let the SDK fail fast.
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=120.0, max_retries=0)
    system = (system + "\n\nReturn ONLY a single JSON object matching this JSON Schema — "
              "no prose, no markdown fences:\n" + _json.dumps(schema.model_json_schema()))
    message = _claude_create_with_backoff(
        client, system, _claude_content(text, image), temperature)
    out = _strip_fences("".join(b.text for b in message.content if getattr(b, "type", "") == "text"))
    try:
        result = schema.model_validate_json(out)
    except Exception:
        raise ExaminerUnavailable("Marking is temporarily unavailable. Please try again shortly.")
    if not check(result):
        raise ExaminerUnavailable("Marking is temporarily unavailable. Please try again shortly.")
    return result


def _order_criteria(raw):
    slots = [None] * 4
    for c in raw:
        low = c.name.lower()
        for keyword, i in (("task", 0), ("coheren", 1), ("lexic", 2), ("gramma", 3)):
            if keyword in low and slots[i] is None:
                slots[i] = c
                break
    if any(s is None for s in slots):
        return raw[:4]
    return slots


def mark_essay(task_type, question, body, word_count, image=None, provider="gemini"):
    """Returns {'overall_band', 'criteria', 'examiner_note'}."""
    block = _essay_block(task_type, question, body, word_count, has_image=image is not None)
    result = _generate(
        text=block, image=image,
        system=MARKING_SYSTEM.format(first_criterion=_first_criterion(task_type)),
        schema=MarkingResult, temperature=0.2,
        check=lambda r: len(r.criteria) >= 4, provider=provider,
    )
    names = [_first_criterion(task_type)] + CRITERIA_TAIL
    criteria = []
    for name, c in zip(names, _order_criteria(result.criteria)):
        band = ielts_round(min(max(c.band, 1.0), 9.0))
        criteria.append({
            "name": name, "band": band, "summary": c.summary,
            "strengths": c.strengths, "issues": [i.model_dump() for i in c.issues],
        })
    mean = sum(c["band"] for c in criteria) / 4
    return {"overall_band": ielts_round(mean), "criteria": criteria,
            "examiner_note": result.examiner_note}


def rewrite_to_band7(task_type, question, body, word_count, marking=None, image=None, provider="gemini"):
    """Returns {'improved_essay', 'changes'}."""
    prompt = _essay_block(task_type, question, body, word_count, has_image=image is not None)
    if marking:
        weaknesses = "\n".join(
            f"- {c['name']} ({c['band']}): {c['summary']}" for c in marking["criteria"])
        prompt += f"\n\nEXAMINER FEEDBACK TO ADDRESS:\n{weaknesses}"
    result = _generate(
        text=prompt, image=image,
        system=REWRITE_SYSTEM, schema=Rewrite, temperature=0.4,
        check=lambda r: bool(r.improved_essay.strip()), provider=provider,
    )
    return {"improved_essay": result.improved_essay.strip(),
            "changes": [c.model_dump() for c in result.changes]}
