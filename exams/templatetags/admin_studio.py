from django import template
from django.db.models import Count

from listening.models import ListeningTest
from reading.models import ReadingTest
from exams.models import (
    ExamSession,
    MockExam,
    PaymentRequest,
    PracticeDrill,
    Sitting,
    SkillAttempt,
    Student,
    Voucher,
    WritingPrompt,
)

register = template.Library()


@register.simple_tag
def model_has_exam_type(cl):
    """True when the admin changelist model has an `exam_type` field."""
    model = getattr(cl, "model", None)
    if model is None:
        return False
    return any(f.name == "exam_type" for f in model._meta.fields)


@register.simple_tag
def changelist_filter_tabs(cl, request):
    """Unified, single-line segmented filter tabs for admin changelists.

    Replaces Django's bulky right-hand #changelist-filter sidebar with one
    consistent horizontal control wherever quick filtering adds value.
    """
    model = getattr(cl, "model", None)
    if model is None or request is None:
        return []
    fields = {f.name for f in model._meta.fields}
    if "exam_type" in fields:
        active = request.GET.get("exam_type__exact", "")
        return [
            {"label": "All", "url": "?", "active": not active},
            {"label": "IELTS", "url": "?exam_type__exact=ielts", "active": active == "ielts"},
            {"label": "CEFR Multi-level", "url": "?exam_type__exact=cefr", "active": active == "cefr"},
        ]
    if model is PaymentRequest:
        active = request.GET.get("status__exact", "")
        return [
            {"label": "All", "url": "?", "active": not active},
            {"label": "Under review", "url": "?status__exact=review", "active": active == "review"},
            {"label": "Awaiting", "url": "?status__exact=awaiting", "active": active == "awaiting"},
            {"label": "Approved", "url": "?status__exact=approved", "active": active == "approved"},
            {"label": "Rejected", "url": "?status__exact=rejected", "active": active == "rejected"},
        ]
    return []


@register.simple_tag
def get_studio_summary():
    # IELTS counts
    ielts_listening = ListeningTest.objects.filter(exam_type="ielts").count()
    ielts_reading = ReadingTest.objects.filter(exam_type="ielts").count()
    ielts_writing = WritingPrompt.objects.filter(exam_type="ielts").count()
    ielts_mocks = MockExam.objects.filter(exam_type="ielts").count()
    ielts_sittings = Sitting.objects.filter(mock_exam__exam_type="ielts").count()
    ielts_drills = PracticeDrill.objects.filter(exam_type="ielts").count()

    # CEFR counts
    cefr_listening = ListeningTest.objects.filter(exam_type="cefr").count()
    cefr_reading = ReadingTest.objects.filter(exam_type="cefr").count()
    cefr_writing = WritingPrompt.objects.filter(exam_type="cefr").count()
    cefr_mocks = MockExam.objects.filter(exam_type="cefr").count()
    cefr_sittings = Sitting.objects.filter(mock_exam__exam_type="cefr").count()
    cefr_drills = PracticeDrill.objects.filter(exam_type="cefr").count()

    # Operations counts
    total_students = Student.objects.count()
    active_sessions = ExamSession.objects.filter(status=ExamSession.Status.IN_PROGRESS).count()
    completed_sessions = ExamSession.objects.filter(status=ExamSession.Status.COMPLETED).count()
    unpublished_sessions = ExamSession.objects.filter(
        status=ExamSession.Status.COMPLETED, results_published=False
    ).count()
    total_skill_attempts = SkillAttempt.objects.filter(completed=True).count()
    total_vouchers = Voucher.objects.count()

    failed_extractions = (
        ListeningTest.objects.filter(status=ListeningTest.Status.EXTRACTION_FAILED).count()
        + ReadingTest.objects.filter(status=ReadingTest.Status.EXTRACTION_FAILED).count()
    )

    live_sittings = list(
        Sitting.objects.filter(is_active=True)
        .select_related("mock_exam")
        .annotate(checked_in=Count("sessions"))
        .order_by("started_at", "-created_at")[:6]
    )
    # Waiting sittings (started_at is None) come first so the teacher sees them immediately.
    live_sittings.sort(key=lambda s: (0 if s.is_waiting else 1, -s.pk))

    recent_sessions = list(
        ExamSession.objects.select_related("student", "mock_exam")
        .order_by("-started_at")[:6]
    )

    return {
        "ielts": {
            "listening": ielts_listening,
            "reading": ielts_reading,
            "writing": ielts_writing,
            "mocks": ielts_mocks,
            "sittings": ielts_sittings,
            "drills": ielts_drills,
            "total": ielts_listening + ielts_reading + ielts_writing + ielts_mocks,
        },
        "cefr": {
            "listening": cefr_listening,
            "reading": cefr_reading,
            "writing": cefr_writing,
            "mocks": cefr_mocks,
            "sittings": cefr_sittings,
            "drills": cefr_drills,
            "total": cefr_listening + cefr_reading + cefr_writing + cefr_mocks,
        },
        "ops": {
            "students": total_students,
            "active_sessions": active_sessions,
            "completed_sessions": completed_sessions,
            "unpublished_sessions": unpublished_sessions,
            "skill_attempts": total_skill_attempts,
            "vouchers": total_vouchers,
            "sittings": Sitting.objects.filter(is_active=True).count(),
            "failed_extractions": failed_extractions,
            "needs_attention": bool(unpublished_sessions or failed_extractions),
        },
        "live_sittings": live_sittings,
        "recent_sessions": recent_sessions,
    }
