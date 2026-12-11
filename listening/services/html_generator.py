import copy
import json
import re

from django.conf import settings
from django.template.loader import render_to_string

_BLANK_TOKEN_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


class GenerationError(Exception):
    pass


def _inject_map_images(data, test, request):
    """Attach each uploaded picture to the block whose questions it covers.

    Matching is by overlap, not by the block's first question: a picture entered
    as "15-20" still lands correctly if the block starts at 14, and a single
    number anywhere inside the block is enough. An uploaded image overrides any
    stored image_url.
    """
    maps = test.map_image_urls() if hasattr(test, "map_image_urls") else []
    if not maps:
        return data
    data = copy.deepcopy(data)
    for part in data.get("parts", []) or data.get("sections", []):
        for block in part.get("blocks", []):
            nums = set(_block_question_numbers(block))
            if not nums:
                continue
            for covered, url in maps:
                if covered & nums:
                    block["image_url"] = _absolutize(url, request)
                    break
    return data


def _block_question_numbers(block):
    """Question numbers in a block, whatever its type."""
    kind = block.get("type")
    if kind == "matching":
        return [s.get("num") for s in (block.get("slots") or []) if isinstance(s.get("num"), int)]
    if kind == "mcq":
        return [q.get("num") for q in (block.get("questions") or []) if isinstance(q.get("num"), int)]
    if kind == "note":
        return [int(m) for row in (block.get("rows") or []) for m in _BLANK_TOKEN_RE.findall(str(row))]
    if kind == "table":
        return [
            int(m)
            for row in (block.get("rows") or [])
            for cell in (row or [])
            for m in _BLANK_TOKEN_RE.findall(str(cell))
        ]
    return []


def _strip_answer_key(data, session):
    """Remove the answer key from the data embedded in the page whenever the
    student isn't meant to see their results.

    In a supervised mock exam the key would otherwise sit in the page source —
    "View source" / DevTools hands the candidate all 40 answers. The server
    re-scores every submission from the database, so the browser never needs
    it. A mode that *does* show instant feedback (a practice drill) opts back
    in with session["showResults"] = True.

    Only applies in session mode: a standalone generated file still ships with
    its key so it can self-score when opened outside the platform.
    """
    if not session or session.get("showResults"):
        return data
    return {k: v for k, v in data.items() if k != "answer_key"}


def _absolutize(url, request):
    """Turn a host-relative media URL (e.g. /media/audio.mp3) into an absolute
    one so the audio still resolves when the generated file is downloaded or
    distributed (opened as file://, hosted on Telegram/R2, etc.), not only when
    viewed on the Django server itself.

    Order of preference: an already-absolute URL is left alone; otherwise the
    request host is used; otherwise settings.SITE_URL; otherwise it's returned
    unchanged (host-relative — only works when served by this Django app)."""
    if not url or url.startswith(("http://", "https://", "//")):
        return url
    if request is not None:
        return request.build_absolute_uri(url)
    base = getattr(settings, "SITE_URL", "") or ""
    if base:
        return base.rstrip("/") + "/" + url.lstrip("/")
    return url


def _absolute_audio_payload(test, request):
    payload = dict(test.audio_payload())
    if payload.get("mode") == "single":
        payload["url"] = _absolutize(payload.get("url"), request)
    else:
        payload["part_urls"] = {
            k: _absolutize(v, request) for k, v in (payload.get("part_urls") or {}).items()
        }
    return payload


def generate_html(test, session=None, extracted_data=None, request=None) -> str:
    """Renders a ListeningTest's extracted_data into the self-contained HTML
    test (gate screens, audio gate, generic note/mcq/matching renderer,
    auto-scoring).

    session: optional dict for exam/practice mode. When present, the page skips
        its own password/ID gates and, on finishing, POSTs answers back to the
        server instead of (or in addition to) showing results client-side.
    extracted_data: optional override, used to serve a filtered subset of the
        test (e.g. a single part for a practice drill). Defaults to the test's
        full extracted_data.
    """
    data = extracted_data if extracted_data is not None else test.extracted_data
    if not data:
        raise GenerationError(
            "This test has no extracted_data yet — run 'Extract with AI' first."
        )
    data = _inject_map_images(data, test, request)
    data = _strip_answer_key(data, session)

    is_cefr = getattr(test, "exam_type", "ielts") == "cefr"
    total_q = 35 if is_cefr else getattr(settings, "LISTENING_TOTAL_QUESTIONS", 40)
    sess = session or None
    context = {
        "test": test,
        "is_cefr": is_cefr,
        "wait_for_teacher": bool(sess and sess.get("waitForTeacher")),
        "teacher_controlled": bool(sess and sess.get("teacherControlled")),
        "sitting_name": (sess or {}).get("sittingName", ""),
        "student_name": (sess or {}).get("studentName", ""),
        "joined_count": (sess or {}).get("joinedCount", 1),
        "config_json": _embeddable_json({
            "password": test.password,
            "slug": test.slug,
            "totalQuestions": total_q,
            "examType": "cefr" if is_cefr else "ielts",
            "testData": data,
            "audio": _absolute_audio_payload(test, request),
            "session": sess,
        }),
    }
    template = "listening/cefr_test_template.html" if is_cefr else "listening/test_template.html"
    return render_to_string(template, context)


def _embeddable_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
