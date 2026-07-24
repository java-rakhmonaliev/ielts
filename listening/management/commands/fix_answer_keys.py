"""Repair already-extracted tests whose matching answers are stored as letters.

Extraction now converts them on the way in, but tests pulled before that fix
still hold "B"/"E"/"I" where the pool holds the option text — they fail
validation, and would score every candidate wrong. This rewrites them in place
so those tests don't have to be extracted again (which costs money and time).

    python manage.py fix_answer_keys                      # report only
    python manage.py fix_answer_keys --apply              # write the changes
    python manage.py fix_answer_keys --revalidate --apply # also refresh stored errors

--revalidate recomputes validation_errors on every extracted test, not only the
ones needing a letter fix. Stored errors are a snapshot from extraction time, so
a test repaired earlier can still be carrying complaints that no longer apply —
and Generate refuses while any are present.
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from listening.models import ListeningTest
from listening.services.validation import (
    canonicalize_matching_answers as reletter_listening,
    canonicalize_multi_select as merge_listening,
    validate_extracted_data as validate_listening,
)
from reading.models import ReadingTest
from reading.services.validation import (
    canonicalize_matching_answers as reletter_reading,
    canonicalize_multi_select as merge_reading,
    validate_extracted_data as validate_reading,
)

TARGETS = (
    (ListeningTest, merge_listening, reletter_listening, validate_listening,
     "LISTENING_TOTAL_QUESTIONS", "Listening"),
    (ReadingTest, merge_reading, reletter_reading, validate_reading,
     "READING_TOTAL_QUESTIONS", "Reading"),
)


class Command(BaseCommand):
    help = "Repair existing tests: merge split choose-N blocks and reletter matching answers."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes. Without this the command only reports what it would do.",
        )
        parser.add_argument(
            "--revalidate",
            action="store_true",
            help="Also refresh stored validation errors on tests that need no letter fix.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        revalidate = options["revalidate"]
        rewritten = 0
        merged = 0
        refreshed = 0

        for model, merger, reletter, validator, total_setting, label in TARGETS:
            total = getattr(settings, total_setting)
            for test in model.objects.exclude(extracted_data=None):
                # Merge split choose-N first, then reletter matching answers —
                # both feed the fresh validation below.
                data, blocks_merged = merger(test.extracted_data)
                data, fixed = reletter(data)

                fresh_errors = validator(data, total)
                stored_errors = test.validation_errors or []
                stale = revalidate and fresh_errors != stored_errors
                changed = fixed or blocks_merged

                if not changed and not stale:
                    continue

                if blocks_merged:
                    merged += blocks_merged
                    self.stdout.write(f"  {label} '{test.title}': {blocks_merged} choose-N block(s) merged")
                if fixed:
                    rewritten += fixed
                    self.stdout.write(f"  {label} '{test.title}': {fixed} answer(s) relettered")
                if stale:
                    refreshed += 1
                    self.stdout.write(
                        f"  {label} '{test.title}': stored errors {len(stored_errors)} "
                        f"-> {len(fresh_errors)}"
                    )

                if not apply_changes:
                    continue

                test.extracted_data = data
                # Stored errors are a snapshot from extraction time; leaving a
                # stale one behind keeps blocking Generate.
                test.validation_errors = fresh_errors
                fields = ["extracted_data", "validation_errors"]
                if changed and test.generated_html:
                    # The stored file still has the old structure baked in.
                    test.generated_html = None
                    fields.append("generated_html")
                    if test.status == model.Status.GENERATED:
                        test.status = model.Status.EXTRACTED
                        fields.append("status")
                test.save(update_fields=fields)

        if not rewritten and not merged and not refreshed:
            self.stdout.write(self.style.SUCCESS("Nothing to do — no changes needed."))
            return

        summary = (
            f"{merged} choose-N block(s) merged, {rewritten} answer(s) relettered, "
            f"{refreshed} test(s) re-validated"
        )
        if apply_changes:
            self.stdout.write(self.style.SUCCESS(f"{summary}. Re-generate the affected tests."))
        else:
            self.stdout.write(self.style.WARNING(f"{summary} would change. Re-run with --apply."))
