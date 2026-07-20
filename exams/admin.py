from django.contrib import admin

from .models import (
    ExamSession,
    ListeningResult,
    MockExam,
    PracticeAttempt,
    PracticeDrill,
    ReadingResult,
    Student,
    WritingPrompt,
    WritingResult,
)

# `help_intro` on a ModelAdmin renders as an instruction panel at the top of
# that model's list page (see templates/admin/change_list.html).


@admin.register(MockExam)
class MockExamAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Mock exams</b> are the full test a student sits — Listening → Reading → Writing, "
        "timed, in one sitting.<br>"
        "<b>To create one:</b> choose a Listening test, a Reading test, and a Writing prompt "
        "(build those first), then set an <b>exam code</b> in the Password field. Share that code "
        "with students — they enter it on the site to begin. Students never see their score; you "
        "review every attempt under <b>Exam sessions</b>."
    )
    list_display = ("title", "listening_test", "reading_test", "writing_prompt", "is_active", "created_at")
    list_filter = ("is_active", "created_at")
    prepopulated_fields = {"slug": ("title",)}


@admin.register(WritingPrompt)
class WritingPromptAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Writing prompts</b> hold the two tasks a student writes.<br>"
        "<b>To create one:</b> write the Task 1 question (attach a chart / graph / map image if the "
        "task needs one) and the Task 2 essay question. Then attach the prompt to a <b>Mock exam</b>."
    )
    list_display = ("title", "created_at")


@admin.register(PracticeDrill)
class PracticeDrillAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Practice drills (optional)</b> are a single skill — or even a single part — that a "
        "student practises with <b>instant feedback</b> (unlike a Mock exam, they see their score "
        "right away).<br>"
        "<b>To create one:</b> pick the skill and its test, and optionally list which parts/sections "
        "to include (e.g. <code>[3]</code> for Reading Section 3 only)."
    )
    list_display = ("title", "skill", "is_active", "created_at")
    list_filter = ("skill", "is_active")
    prepopulated_fields = {"slug": ("title",)}


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Exam sessions are where you review results.</b> Each row is one student's attempt at a "
        "Mock exam, with their Listening and Reading scores (out of 40) and whether Writing was "
        "submitted. Open a session for the full per-question breakdown and the student's writing.<br>"
        "You don't create these — they appear automatically as students take exams."
    )
    list_display = (
        "student",
        "mock_exam",
        "status",
        "listening_score",
        "reading_score",
        "writing_submitted",
        "started_at",
        "completed_at",
    )
    list_filter = ("status", "mock_exam", "started_at")
    search_fields = ("student__full_name",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "student", "mock_exam", "listening_result", "reading_result", "writing_result"
        )

    @admin.display(description="Listening")
    def listening_score(self, obj):
        r = getattr(obj, "listening_result", None)
        return f"{r.score} / 40" if r else "—"

    @admin.display(description="Reading")
    def reading_score(self, obj):
        r = getattr(obj, "reading_result", None)
        return f"{r.score} / 40" if r else "—"

    @admin.display(description="Writing", boolean=True)
    def writing_submitted(self, obj):
        return getattr(obj, "writing_result", None) is not None


# ---------------------------------------------------------------------------
# Underlying records — saved automatically. Read-only-ish; the instructor
# normally reviews under Exam sessions, but these stay browsable.
# ---------------------------------------------------------------------------
@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Students</b> are created automatically when someone enters their name to start an exam. "
        "You normally review attempts under <b>Exam sessions</b>, not here."
    )
    list_display = ("full_name", "created_at")
    search_fields = ("full_name",)


@admin.register(ListeningResult)
class ListeningResultAdmin(admin.ModelAdmin):
    help_intro = (
        "Listening results are saved automatically when a student submits. Review them in context "
        "under <b>Exam sessions</b>."
    )
    list_display = ("session", "score", "tab_switches", "submitted_at")


@admin.register(ReadingResult)
class ReadingResultAdmin(admin.ModelAdmin):
    help_intro = (
        "Reading results are saved automatically when a student submits. Review them in context "
        "under <b>Exam sessions</b>."
    )
    list_display = ("session", "score", "tab_switches", "submitted_at")


@admin.register(WritingResult)
class WritingResultAdmin(admin.ModelAdmin):
    help_intro = (
        "Writing answers are saved here automatically. There is no auto-grading — open a row to read "
        "the student's Task 1 and Task 2 (with word counts)."
    )
    list_display = ("session", "task1_word_count", "task2_word_count", "submitted_at")


@admin.register(PracticeAttempt)
class PracticeAttemptAdmin(admin.ModelAdmin):
    help_intro = "Auto-saved record of a completed <b>practice drill</b>."
    list_display = ("drill", "student_name", "score", "total", "submitted_at")
    list_filter = ("drill",)
