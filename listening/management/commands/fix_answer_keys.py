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
from listening.services.validation import canonicalize_matching_answers as fix_listening
from listening.services.validation import validate_extracted_data as validate_listening
from reading.models import ReadingTest
from reading.services.validation import canonicalize_matching_answers as fix_reading
from reading.services.validation import validate_extracted_data as validate_reading

TARGETS = (
    (ListeningTest, fix_listening, validate_listening, "LISTENING_TOTAL_QUESTIONS", "Listening"),
    (ReadingTest, fix_reading, validate_reading, "READING_TOTAL_QUESTIONS", "Reading"),
)


class Command(BaseCommand):
    help = "Convert lettered matching answers to their option text on existing tests."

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
        refreshed = 0

        for model, fixer, validator, total_setting, label in TARGETS:
            total = getattr(settings, total_setting)
            for test in model.objects.exclude(extracted_data=None):
                data, fixed = fixer(test.extracted_data)

                fresh_errors = validator(data, total)
                stored_errors = test.validation_errors or []
                stale = revalidate and fresh_errors != stored_errors

                if not fixed and not stale:
                    continue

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
                if fixed and test.generated_html:
                    # The stored file still has the old key baked in.
                    test.generated_html = None
                    fields.append("generated_html")
                    if test.status == model.Status.GENERATED:
                        test.status = model.Status.EXTRACTED
                        fields.append("status")
                test.save(update_fields=fields)

        if not rewritten and not refreshed:
            self.stdout.write(self.style.SUCCESS("Nothing to do — no lettered answers or stale errors."))
            return

        summary = f"{rewritten} answer(s) relettered, {refreshed} test(s) re-validated"
        if apply_changes:
            self.stdout.write(self.style.SUCCESS(f"{summary}. Re-generate the affected tests."))
        else:
            self.stdout.write(self.style.WARNING(f"{summary} would change. Re-run with --apply."))
