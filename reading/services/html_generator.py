import copy
import json
import re

_BLANK_TOKEN_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")

from django.conf import settings
from django.template.loader import render_to_string


class GenerationError(Exception):
    pass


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
    """Make a host-relative media URL absolute so an uploaded diagram/map still
    resolves when the generated file is downloaded or distributed."""
    if not url or url.startswith(("http://", "https://", "//")):
        return url
    if request is not None:
        return request.build_absolute_uri(url)
    base = getattr(settings, "SITE_URL", "") or ""
    if base:
        return base.rstrip("/") + "/" + url.lstrip("/")
    return url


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
    for section in data.get("sections", []):
        for block in section.get("blocks", []):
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


def generate_html(test, session=None, extracted_data=None, request=None) -> str:
    """Renders a ReadingTest's extracted_data into the self-contained HTML test:
    gate screens, split passage/questions panes per section, a countdown timer,
    generic note/mcq/matching renderer, auto-scoring.

    session: optional dict for exam/practice mode. When present, the page skips
        its own password/ID gates and POSTs answers back to the server on finish.
    extracted_data: optional override to serve a filtered subset (e.g. a single
        section for a practice drill). Defaults to the test's full data.
    """
    data = extracted_data if extracted_data is not None else test.extracted_data
    if not data:
        raise GenerationError(
            "This test has no extracted_data yet — run 'Extract with AI' first."
        )
    data = _inject_map_images(data, test, request)
    data = _strip_answer_key(data, session)

    # One JSON blob in a <script type="application/json"> block — see the note
    # in the listening generator for why the JavaScript stays free of Django
    # template tags.
    context = {
        "test": test,
        "config_json": _embeddable_json({
            "password": test.password,
            "slug": test.slug,
            "totalQuestions": settings.READING_TOTAL_QUESTIONS,
            # A practice drill that serves only some passages gets a proportional
            # timer (60 min / 3 passages = 20 min each), not the full paper's time.
            "durationMinutes": _scaled_duration(test, data, "sections"),
            "testData": data,
            "session": session or None,
        }),
    }
    return render_to_string("reading/test_template.html", context)


def _scaled_duration(test, data, key):
    """Time proportional to how much of the paper is served. A drill limited to
    a subset of sections/parts gets its share of the full duration (e.g. one of
    three reading passages = 60/3 = 20 min); the whole paper keeps its full time."""
    full = (test.extracted_data or {}).get(key, []) or []
    shown = data.get(key, []) if isinstance(data, dict) else []
    if full and shown and len(shown) < len(full):
        return max(1, round(test.duration_minutes * len(shown) / len(full)))
    return test.duration_minutes


def _embeddable_json(data: dict) -> str:
    # json.dumps output is safe to drop inside a <script> tag as-is except
    # for a literal "</script>" sequence inside a string value, which would
    # terminate the tag early — neutralize it defensively.
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
