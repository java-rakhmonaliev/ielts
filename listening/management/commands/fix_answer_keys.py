"""Repair already-extracted tests whose matching answers are stored as letters.

Extraction now converts them on the way in, but tests pulled before that fix
still hold "B"/"E"/"I" where the pool holds the option text — they fail
validation, and would score every candidate wrong. This rewrites them in place
so those tests don't have to be extracted again (which costs money and time).

    python manage.py fix_answer_keys            # report only
    python manage.py fix_answer_keys --apply    # write the changes
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from listening.models import ListeningTest
from listening.services.validation import canonicalize_matching_answers as fix_listening
from listening.services.validation import validate_extracted_data as validate_listening
from reading.models import ReadingTest
from reading.services.validation import canonicalize_matching_answers as fix_reading
from reading.services.validation import validate_extracted_data as validate_reading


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
        rewritten = 0

        for model, fixer, validator, total, label in (
            (ListeningTest, fix_listening, validate_listening,
             settings.LISTENING_TOTAL_QUESTIONS, "Listening"),
            (ReadingTest, fix_reading, validate_reading,
             settings.READING_TOTAL_QUESTIONS, "Reading"),
        ):
            for test in model.objects.exclude(extracted_data=None):
                data, fixed = fixer(test.extracted_data)
                if not fixed:
                    continue
                rewritten += fixed
                self.stdout.write(f"  {label} '{test.title}': {fixed} answer(s)")
                if apply_changes:
                    test.extracted_data = data
                    # Re-validate: the stored errors were raised against the old
                    # lettered key, so leaving them would keep blocking Generate
                    # even though the data is now correct.
                    test.validation_errors = validator(data, total)
                    fields = ["extracted_data", "validation_errors"]
                    # The stored file still has the old key baked in.
                    if test.generated_html:
                        test.generated_html = None
                        fields.append("generated_html")
                        if test.status == model.Status.GENERATED:
                            test.status = model.Status.EXTRACTED
                            fields.append("status")
                    test.save(update_fields=fields)

        if not rewritten:
            self.stdout.write(self.style.SUCCESS("Nothing to fix — no lettered matching answers found."))
            return

        if apply_changes:
            self.stdout.write(self.style.SUCCESS(f"Rewrote {rewritten} answer(s). Re-generate those tests."))
        else:
            self.stdout.write(
                self.style.WARNING(f"{rewritten} answer(s) would be rewritten. Re-run with --apply.")
            )
