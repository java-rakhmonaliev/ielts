"""Repair already-extracted tests whose matching answers are stored as letters.

Extraction now converts them on the way in, but tests pulled before that fix
still hold "B"/"E"/"I" where the pool holds the option text — they fail
validation, and would score every candidate wrong. This rewrites them in place
so those tests don't have to be extracted again (which costs money and time).

    python manage.py fix_answer_keys            # report only
    python manage.py fix_answer_keys --apply    # write the changes
"""

from django.core.management.base import BaseCommand

from listening.models import ListeningTest
from listening.services.validation import canonicalize_matching_answers as fix_listening
from reading.models import ReadingTest
from reading.services.validation import canonicalize_matching_answers as fix_reading


class Command(BaseCommand):
    help = "Convert lettered matching answers to their option text on existing tests."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes. Without this the command only reports what it would do.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        total = 0

        for model, fixer, label in (
            (ListeningTest, fix_listening, "Listening"),
            (ReadingTest, fix_reading, "Reading"),
        ):
            for test in model.objects.exclude(extracted_data=None):
                data, fixed = fixer(test.extracted_data)
                if not fixed:
                    continue
                total += fixed
                self.stdout.write(f"  {label} '{test.title}': {fixed} answer(s)")
                if apply_changes:
                    test.extracted_data = data
                    # The stored file still has the old key baked in.
                    if test.generated_html:
                        test.generated_html = None
                        if test.status == model.Status.GENERATED:
                            test.status = model.Status.EXTRACTED
                        test.save(update_fields=["extracted_data", "generated_html", "status"])
                    else:
                        test.save(update_fields=["extracted_data"])

        if not total:
            self.stdout.write(self.style.SUCCESS("Nothing to fix — no lettered matching answers found."))
            return

        if apply_changes:
            self.stdout.write(self.style.SUCCESS(f"Rewrote {total} answer(s). Re-generate those tests."))
        else:
            self.stdout.write(
                self.style.WARNING(f"{total} answer(s) would be rewritten. Re-run with --apply.")
            )
