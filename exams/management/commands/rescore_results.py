"""
Recompute stored Listening/Reading scores from the answers already on record.

A submitted score is a snapshot taken by the scoring code as it stood that day.
When a marking bug is fixed, results already in the database keep the wrong
number — and those are the ones students were told. This command re-derives
every score from the answers that were actually submitted, so a fix reaches the
results that have already gone out.

Run it after any change to exams/services/scoring.py:

    python manage.py rescore_results            # report only
    python manage.py rescore_results --apply    # write the corrected scores
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from exams.models import ListeningResult, ReadingResult
from exams.services.scoring import score_answers


class Command(BaseCommand):
    help = "Recompute Listening/Reading scores from stored answers."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the corrected scores. Without it, only reports what would change.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        changed = []
        checked = 0

        for label, model, test_attr in (
            ("Listening", ListeningResult, "listening_test"),
            ("Reading", ReadingResult, "reading_test"),
        ):
            results = model.objects.select_related(
                "session__student", f"session__mock_exam__{test_attr}"
            )
            for result in results:
                test = getattr(result.session.mock_exam, test_attr, None)
                data = getattr(test, "extracted_data", None)
                if not data:
                    self.stdout.write(
                        f"  skipped {label} for {result.session.student} — "
                        "the paper has no extracted data to score against."
                    )
                    continue
                checked += 1
                score, total = score_answers(data, result.answers)
                if score != result.score:
                    changed.append((label, result, result.score, score, total))

        if not changed:
            self.stdout.write(self.style.SUCCESS(
                f"Checked {checked} result(s); every stored score already matches."
            ))
            return

        self.stdout.write(f"Checked {checked} result(s). {len(changed)} would change:\n")
        for label, result, old, new, total in changed:
            direction = "up" if new > old else "down"
            self.stdout.write(
                f"  {result.session.student} — {label}: {old} -> {new} / {total}  ({direction})"
            )

        if not apply_changes:
            self.stdout.write(self.style.WARNING(
                "\nNothing written. Re-run with --apply to save these scores."
            ))
            return

        with transaction.atomic():
            for _label, result, _old, new, _total in changed:
                result.score = new
                result.save(update_fields=["score"])
        self.stdout.write(self.style.SUCCESS(f"\nUpdated {len(changed)} result(s)."))
