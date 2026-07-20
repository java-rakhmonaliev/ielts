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

# NOTE: this is minimal registration so the models are usable. The full
# instructor dashboard (score breakdowns, statistics, filters) is Phase 7.


@admin.register(MockExam)
class MockExamAdmin(admin.ModelAdmin):
    list_display = ("title", "listening_test", "reading_test", "writing_prompt", "is_active", "created_at")
    list_filter = ("is_active", "created_at")
    prepopulated_fields = {"slug": ("title",)}


@admin.register(WritingPrompt)
class WritingPromptAdmin(admin.ModelAdmin):
    list_display = ("title", "created_at")


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    list_display = ("student", "mock_exam", "status", "started_at", "completed_at")
    list_filter = ("status", "mock_exam", "started_at")


@admin.register(PracticeDrill)
class PracticeDrillAdmin(admin.ModelAdmin):
    list_display = ("title", "skill", "is_active", "created_at")
    list_filter = ("skill", "is_active")
    prepopulated_fields = {"slug": ("title",)}


admin.site.register(Student)
admin.site.register(PracticeAttempt)
admin.site.register(ListeningResult)
admin.site.register(ReadingResult)
admin.site.register(WritingResult)
