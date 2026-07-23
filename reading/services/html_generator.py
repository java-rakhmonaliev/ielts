import copy
import json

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
    """Fill each matching block's image from backend-uploaded map images (keyed
    by the block's first question number). Uploaded image overrides any stored
    image_url — maps are pure uploads, no manual links."""
    maps = test.map_image_urls() if hasattr(test, "map_image_urls") else {}
    if not maps:
        return data
    data = copy.deepcopy(data)
    for section in data.get("sections", []):
        for block in section.get("blocks", []):
            if block.get("type") != "matching":
                continue
            nums = [s.get("num") for s in (block.get("slots") or []) if isinstance(s.get("num"), int)]
            if nums and min(nums) in maps:
                block["image_url"] = _absolutize(maps[min(nums)], request)
    return data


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
            "durationMinutes": test.duration_minutes,
            "testData": data,
            "session": session or None,
        }),
    }
    return render_to_string("reading/test_template.html", context)


def _embeddable_json(data: dict) -> str:
    # json.dumps output is safe to drop inside a <script> tag as-is except
    # for a literal "</script>" sequence inside a string value, which would
    # terminate the tag early — neutralize it defensively.
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
