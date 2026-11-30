def exam_mode(request):
    """Context processor providing the currently selected exam type ('ielts' or 'cefr').

    Students or visitors can switch modes at any time via a switch pill or query param ?exam=cefr/ielts.
    The selection is persisted in their session.
    """
    param = (request.GET.get("exam") or "").strip().lower()
    if param in ("ielts", "cefr"):
        try:
            request.session["exam_type"] = param
        except Exception:
            pass

    try:
        current = request.session.get("exam_type", "ielts")
    except Exception:
        current = "ielts"

    if current not in ("ielts", "cefr"):
        current = "ielts"

    return {
        "current_exam_type": current,
        "is_cefr_mode": current == "cefr",
        "is_ielts_mode": current == "ielts",
    }

