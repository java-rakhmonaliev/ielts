from django import template

from listening.models import ListeningTest
from reading.models import ReadingTest
from exams.models import (
    ExamSession,
    MockExam,
    OfflineBooking,
    PracticeDrill,
    Sitting,
    SkillAttempt,
    SpeakingBooking,
    Student,
    WritingPrompt,
)

register = template.Library()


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
    cefr_drills = PracticeDrill.objects.filter(exam_type="cefr").count()

    # Operations counts
    total_students = Student.objects.count()
    active_sessions = ExamSession.objects.filter(status=ExamSession.Status.IN_PROGRESS).count()
    completed_sessions = ExamSession.objects.filter(status=ExamSession.Status.COMPLETED).count()
    total_skill_attempts = SkillAttempt.objects.filter(completed=True).count()
    speaking_bookings = SpeakingBooking.objects.count()
    offline_bookings = OfflineBooking.objects.count()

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
            "drills": cefr_drills,
            "total": cefr_listening + cefr_reading + cefr_writing + cefr_mocks,
        },
        "ops": {
            "students": total_students,
            "active_sessions": active_sessions,
            "completed_sessions": completed_sessions,
            "skill_attempts": total_skill_attempts,
            "speaking_bookings": speaking_bookings,
            "offline_bookings": offline_bookings,
        },
    }

