"""
Fresh start: wipe all operational/user data and unpublish every test, keeping
the test CONTENT (extracted_data / generated files) and staff/superuser logins.

Deletes: exam sessions + their results, skill/practice attempts, speaking
bookings & slots, Telegram verifications, enrollments, sittings, students, and
non-staff (platform) user accounts. Then sets published=False on all mocks,
listening/reading tests and writing prompts — so nothing is student-facing until
you curate it.

    python manage.py flush_operational_data          # dry run (shows counts)
    python manage.py flush_operational_data --yes     # actually wipe

Take a database backup first. This is irreversible.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = "Wipe operational data and unpublish all content (keeps test content + staff). Use --yes."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Actually perform the wipe.")

    def handle(self, *args, **options):
        from exams.models import (
            Enrollment, ExamSession, MockExam, PracticeAttempt, SkillAttempt,
            Sitting, SpeakingBooking, SpeakingSlot, Student, TelegramAuth, WritingPrompt,
        )
        from listening.models import ListeningTest
        from reading.models import ReadingTest

        User = get_user_model()
        platform_users = User.objects.filter(is_staff=False, is_superuser=False)

        counts = {
            "exam sessions": ExamSession.objects.count(),
            "skill attempts": SkillAttempt.objects.count(),
            "practice attempts": PracticeAttempt.objects.count(),
            "speaking bookings": SpeakingBooking.objects.count(),
            "speaking slots": SpeakingSlot.objects.count(),
            "telegram verifications": TelegramAuth.objects.count(),
            "enrollments": Enrollment.objects.count(),
            "sittings": Sitting.objects.count(),
            "students": Student.objects.count(),
            "platform user accounts": platform_users.count(),
        }
        self.stdout.write("Would delete:")
        for k, v in counts.items():
            self.stdout.write(f"  {v:>6}  {k}")
        self.stdout.write(
            "And unpublish "
            f"{MockExam.objects.count()} mocks, {ListeningTest.objects.count()} listening, "
            f"{ReadingTest.objects.count()} reading, {WritingPrompt.objects.count()} writing "
            "(content kept, staff/superusers kept)."
        )

        if not options["yes"]:
            self.stdout.write(self.style.WARNING("\nDry run. Re-run with --yes to perform the wipe."))
            return

        with transaction.atomic():
            SkillAttempt.objects.all().delete()
            PracticeAttempt.objects.all().delete()
            SpeakingBooking.objects.all().delete()
            SpeakingSlot.objects.all().delete()
            TelegramAuth.objects.all().delete()
            Enrollment.objects.all().delete()
            ExamSession.objects.all().delete()   # cascades listening/reading/writing results
            Sitting.objects.all().delete()
            Student.objects.all().delete()
            platform_users.delete()

            MockExam.objects.update(published=False)
            WritingPrompt.objects.update(published=False)
            ListeningTest.objects.update(published=False)
            ReadingTest.objects.update(published=False)

        self.stdout.write(self.style.SUCCESS(
            "\nFresh start complete. All content is now unpublished — publish the good tests "
            "and delete the junk ones from the admin."
        ))
