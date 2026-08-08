"""
Run the AI Writing assessment over submitted essays (a suggestion for the
examiner — it never publishes anything).

    python manage.py assess_writing            # only ones not assessed yet
    python manage.py assess_writing --all      # re-assess every submission
    python manage.py assess_writing --mock 3   # limit to one mock exam (by id)
"""

from django.core.management.base import BaseCommand

from exams.models import WritingResult
from exams.services.writing_ai import WritingAIError, assess_writing


class Command(BaseCommand):
    help = "AI-assess submitted Writing (suggestions for the examiner)."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Re-assess even already-assessed ones.")
        parser.add_argument("--mock", type=int, default=None, help="Limit to one mock exam id.")

    def handle(self, *args, **options):
        qs = WritingResult.objects.select_related("session__mock_exam__writing_prompt")
        if not options["all"]:
            qs = qs.filter(ai_assessed_at__isnull=True)
        if options["mock"]:
            qs = qs.filter(session__mock_exam_id=options["mock"])

        done = skipped = errors = 0
        for writing in qs:
            if not (writing.task1_text or writing.task2_text):
                skipped += 1
                continue
            try:
                assess_writing(writing)
                done += 1
                self.stdout.write(f"  ✓ {writing.session}")
            except WritingAIError as exc:
                errors += 1
                self.stderr.write(f"  ✗ {writing.session}: {exc}")

        self.stdout.write(self.style.SUCCESS(
            f"Assessed {done}, skipped {skipped} (no writing), {errors} error(s)."
        ))
