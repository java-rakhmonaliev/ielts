"""
Data model for the mock-exam platform layer that sits on top of the existing
Listening and Reading test generators.

Two distinct products live here, kept as separate models on purpose (see the
scope decision in docs/design-notes.md):

  * MockExam    — a strict, full mock: Listening -> Reading -> Writing in one
                  timed session. The student never sees a score; results are
                  reviewed in admin only.
  * PracticeDrill — a single skill, optionally a single part/section ("today,
                  only Reading Section 3"). The student sees their raw score
                  immediately, and the attempt is still recorded for the
                  instructor.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

from .services import bands


def _unique_slug(model, base_title, fallback, pk=None):
    base = slugify(base_title) or fallback
    slug = base
    counter = 2
    while model.objects.filter(slug=slug).exclude(pk=pk).exists():
        slug = f"{base}-{counter}"
        counter += 1
    return slug


class Student(models.Model):
    full_name = models.CharField(max_length=200)
    contact = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="student",
    )
    telegram_id = models.BigIntegerField(null=True, blank=True, unique=True)
    is_pro = models.BooleanField(default=False, verbose_name="Pro member")
    pro_since = models.DateTimeField(null=True, blank=True)
    full_access = models.BooleanField(
        default=False, verbose_name="Full access",
        help_text="Everything free — unlimited practice and all mocks (school students).",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.full_name

    @property
    def is_registered(self):
        return self.user_id is not None

    @property
    def is_approved(self):
        return bool(self.user_id and self.user.is_active)

    @property
    def email(self):
        return self.user.email if self.user_id else ""


class WritingPrompt(models.Model):
    class ExamType(models.TextChoices):
        IELTS = "ielts", "IELTS"
        CEFR = "cefr", "CEFR Multi-level"

    title = models.CharField(max_length=200)
    exam_type = models.CharField(
        max_length=10,
        choices=ExamType.choices,
        default=ExamType.IELTS,
        blank=True,
        help_text="IELTS (Task 1 Report + Task 2 Essay) or CEFR Multi-level (Task 1 Letter/Email + Task 2 Essay).",
    )
    task1_question = models.TextField(
        help_text="Task 1 prompt (e.g. describe the chart/process/map for IELTS, or letter/email for CEFR)."
    )
    task1_image = models.FileField(
        upload_to="writing_task1/%Y/%m/",
        blank=True,
        null=True,
        help_text="Optional image for Task 1 (chart/graph/diagram/map). Uploaded — no link needed.",
    )
    task2_question = models.TextField(help_text="Task 2 essay prompt.")
    published = models.BooleanField(
        default=False,
        help_text="Show this in the student Writing practice catalogue. Off = internal/draft.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class MockExam(models.Model):
    """A strict, full mock exam. All three skills required; results hidden from
    the student and reviewed in admin."""

    class ExamType(models.TextChoices):
        IELTS = "ielts", "IELTS"
        CEFR = "cefr", "CEFR Multi-level"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    exam_type = models.CharField(
        max_length=10,
        choices=ExamType.choices,
        default=ExamType.IELTS,
        blank=True,
        help_text="IELTS or CEFR Multi-level.",
    )
    password = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Exam code",
        help_text="Code students type on /exam/ to enter this mock. Leave blank if only offered on the self-serve dashboard.",
    )
    wait_for_teacher = models.BooleanField(
        default=True,
        help_text="Hold students who enter with the exam code in the waiting room until you press Start Mock.",
    )
    started_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Set automatically when you press Start Mock. Blank means students wait for GOAT teacher.",
    )
    published = models.BooleanField(
        default=False,
        help_text="Offer this mock to logged-in self-serve students on their dashboard.",
    )
    listening_test = models.ForeignKey(
        "listening.ListeningTest", on_delete=models.PROTECT, related_name="mock_exams"
    )
    reading_test = models.ForeignKey(
        "reading.ReadingTest", on_delete=models.PROTECT, related_name="mock_exams"
    )
    writing_prompt = models.ForeignKey(
        WritingPrompt, on_delete=models.PROTECT, related_name="mock_exams",
        null=True, blank=True,
        help_text="Leave blank for a mini mock — Listening + Reading only, scored "
                  "instantly with no Writing to mark.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def is_waiting(self):
        return bool(self.wait_for_teacher and self.started_at is None)

    @property
    def has_writing(self):
        """A full mock includes Writing; a mini mock (Listening + Reading) does not."""
        return self.writing_prompt_id is not None

    @property
    def format_label(self):
        return "Full mock" if self.has_writing else "Mini mock"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _unique_slug(MockExam, self.title, "mock-exam", self.pk)
        super().save(*args, **kwargs)


class Sitting(models.Model):
    """One supervised administration of a mock to a group — 'Cambridge 21, March
    class'. The exam code students type belongs here, not on the mock, so the same
    mock can be run for many classes without their results merging: each Sitting
    is its own results/ranking bucket. Platform self-serve attempts have no
    Sitting (they're individual)."""

    mock_exam = models.ForeignKey(MockExam, on_delete=models.PROTECT, related_name="sittings")
    name = models.CharField(max_length=200, help_text="e.g. 'March morning class'.")
    code = models.CharField(
        max_length=100, unique=True,
        help_text="The exam code this class types on the /exam page to begin.",
    )
    wait_for_teacher = models.BooleanField(
        default=True,
        help_text="Hold students in a waiting room after they enter their name until you press Start Mock.",
    )
    started_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Set automatically when the teacher clicks Start Mock. Blank means students wait in the lobby.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_waiting(self):
        return bool(self.wait_for_teacher and self.started_at is None)

    def __str__(self):
        return f"{self.name} — {self.mock_exam.title}"


class Enrollment(models.Model):
    """A paid/granted right for one registered student to sit one mock.

    This replaces a shareable exam code as the gate for account-based sitting:
    the entitlement is tied to the account, so it can't be passed around. The
    instructor creates it after confirming payment (in Telegram)."""

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    mock_exam = models.ForeignKey(MockExam, on_delete=models.CASCADE, related_name="enrollments")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "mock_exam")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} → {self.mock_exam.title}"


class SpeakingSlot(models.Model):
    """A time an examiner is available for a Speaking test. Students book one from
    their portal; the examiner runs it (online or in person) and records a band."""

    class Mode(models.TextChoices):
        ONLINE = "online", "Online"
        OFFLINE = "offline", "In person"

    starts_at = models.DateTimeField()
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.ONLINE)
    details = models.CharField(
        max_length=300, blank=True,
        help_text="Meeting link (online) or address (in person) — shown to the student who books.",
    )
    capacity = models.PositiveIntegerField(default=1, help_text="How many can book this time.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["starts_at"]

    def __str__(self):
        return f"{self.starts_at:%d %b %Y %H:%M} ({self.get_mode_display()})"

    @property
    def booked_count(self):
        return self.bookings.count()

    @property
    def is_full(self):
        return self.booked_count >= self.capacity


class SpeakingBooking(models.Model):
    slot = models.ForeignKey(SpeakingSlot, on_delete=models.CASCADE, related_name="bookings")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="speaking_bookings")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed = models.BooleanField(default=False, help_text="Paid & confirmed (else awaiting payment).")
    band = models.DecimalField(
        max_digits=3, decimal_places=1, null=True, blank=True, verbose_name="Speaking band",
        help_text="Band 0–9 in half steps.",
    )
    feedback = models.TextField(blank=True)

    class Meta:
        unique_together = ("slot", "student")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.slot}"


class OfflineExam(models.Model):
    """A supervised, in-centre CD exam a student can book: a venue on a date at a
    time, with a price and its own Speaking slots. This is the CD Offline flow —
    pick a venue + time (like IELTS Zone), confirm a Speaking slot, book a seat."""

    venue = models.CharField(
        max_length=200,
        help_text='e.g. "Amir Temur Branch, 1st floor — Morning shift"',
    )
    maps_url = models.URLField(blank=True, help_text="Google Maps link to the venue.")
    date = models.DateField()
    start_time = models.TimeField(help_text="Main test start time.")
    price = models.CharField(max_length=60, blank=True, help_text='Shown as-is, e.g. "UZS 150,000".')
    fmt = models.CharField("format", max_length=60, default="IELTS on computer")
    results_note = models.CharField(max_length=120, default="Results expected in 1 to 2 days")
    capacity = models.PositiveIntegerField(default=20, help_text="Total seats for this sitting.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["date", "start_time"]

    def __str__(self):
        return f"{self.venue} — {self.date:%d %b %Y} {self.start_time:%H:%M}"

    @property
    def booked_count(self):
        return self.bookings.count()

    @property
    def seats_left(self):
        return max(0, self.capacity - self.booked_count)

    @property
    def is_full(self):
        return self.booked_count >= self.capacity


class OfflineSpeakingSlot(models.Model):
    """A Speaking interview time offered for a given offline exam (the student
    picks one on the confirm page)."""

    exam = models.ForeignKey(OfflineExam, on_delete=models.CASCADE, related_name="speaking_slots")
    starts_at = models.DateTimeField()
    capacity = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["starts_at"]

    def __str__(self):
        return f"{self.starts_at:%d %b %Y %H:%M}"

    @property
    def booked_count(self):
        return self.bookings.count()

    @property
    def is_full(self):
        return self.booked_count >= self.capacity


class OfflineBooking(models.Model):
    exam = models.ForeignKey(OfflineExam, on_delete=models.CASCADE, related_name="bookings")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="offline_bookings")
    speaking_slot = models.ForeignKey(
        OfflineSpeakingSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name="bookings")
    confirmed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("exam", "student")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.exam}"


class PaymentRequest(models.Model):
    """A manual, bot-confirmed payment. The student pays card-to-card and sends a
    receipt to the Telegram bot; an admin approves it (in Telegram or the admin),
    which grants what was paid for. No payment gateway / merchant account.

    Three things are bought: Pro (unlimited practice), a single online mock, and
    a CD Offline seat."""

    class Purpose(models.TextChoices):
        PRO = "pro", "Pro upgrade"
        MOCK = "mock", "Online mock"
        OFFLINE = "offline", "CD Offline seat"
        SPEAKING = "speaking", "Speaking test"

    class Status(models.TextChoices):
        AWAITING = "awaiting", "Awaiting receipt"
        REVIEW = "review", "Under review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="payment_requests")
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.PRO)
    amount = models.CharField(max_length=60, blank=True, help_text="What the student was asked to pay, shown as-is.")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AWAITING)
    receipt_file_id = models.CharField(max_length=200, blank=True, help_text="Telegram photo id of the receipt.")
    mock_exam = models.ForeignKey("MockExam", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    offline_booking = models.ForeignKey("OfflineBooking", on_delete=models.CASCADE, null=True, blank=True, related_name="payments")
    speaking_booking = models.ForeignKey("SpeakingBooking", on_delete=models.CASCADE, null=True, blank=True, related_name="payments")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.get_purpose_display()} ({self.status})"

    @property
    def label(self):
        """Short human name of what's being bought (for messages/instructions)."""
        if self.purpose == self.Purpose.MOCK and self.mock_exam_id:
            return self.mock_exam.title
        if self.purpose == self.Purpose.OFFLINE and self.offline_booking_id:
            return self.offline_booking.exam.venue
        if self.purpose == self.Purpose.SPEAKING and self.speaking_booking_id:
            return f"Speaking test — {self.speaking_booking.slot}"
        return "Pro — unlimited practice"

    def grant(self):
        """Apply what was paid for. Idempotent."""
        from django.utils import timezone
        s = self.student
        if self.purpose == self.Purpose.PRO:
            if not s.is_pro:
                s.is_pro = True
                s.pro_since = timezone.now()
                s.save(update_fields=["is_pro", "pro_since"])
        elif self.purpose == self.Purpose.MOCK and self.mock_exam_id:
            Enrollment.objects.get_or_create(student=s, mock_exam=self.mock_exam)
        elif self.purpose == self.Purpose.OFFLINE and self.offline_booking_id:
            b = self.offline_booking
            if not b.confirmed:
                b.confirmed = True
                b.save(update_fields=["confirmed"])
        elif self.purpose == self.Purpose.SPEAKING and self.speaking_booking_id:
            b = self.speaking_booking
            if not b.confirmed:
                b.confirmed = True
                b.save(update_fields=["confirmed"])

    def student_notice(self):
        """The message the student gets when their payment is approved."""
        if self.purpose == self.Purpose.PRO:
            return "🎉 You're Pro! Unlimited practice in every skill is unlocked."
        if self.purpose == self.Purpose.MOCK:
            return f"✅ Payment confirmed — your mock “{self.label}” is unlocked. Start it any time in My tests."
        if self.purpose == self.Purpose.OFFLINE and self.offline_booking_id:
            b = self.offline_booking
            return (f"✅ Seat confirmed — {b.exam.venue}\n🗓 {b.exam.date:%a %d %b %Y} at {b.exam.start_time:%H:%M}"
                    "\n🪪 Bring your passport, arrive 15 min early.")
        if self.purpose == self.Purpose.SPEAKING and self.speaking_booking_id:
            return f"✅ Speaking test confirmed — {self.speaking_booking.slot}."
        return "✅ Payment confirmed."


class Voucher(models.Model):
    """A coupon a school student redeems for full access (unlimited practice and
    all mocks, free). One shared code can serve a whole cohort."""

    code = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=120, blank=True, help_text="Internal note, e.g. 'Wunderkind LC · Spring 2026'.")
    is_active = models.BooleanField(default=True)
    max_uses = models.PositiveIntegerField(default=0, help_text="How many students may redeem it. 0 = unlimited.")
    expires_at = models.DateTimeField(null=True, blank=True, help_text="After this the code stops working. Blank = never.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    @property
    def used_count(self):
        return self.redemptions.count()

    def is_redeemable(self):
        from django.utils import timezone
        if not self.is_active:
            return False
        if self.expires_at and timezone.now() > self.expires_at:
            return False
        if self.max_uses and self.used_count >= self.max_uses:
            return False
        return True


class VoucherRedemption(models.Model):
    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="redemptions")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="voucher_redemptions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("voucher", "student")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.voucher.code}"


class SkillAttempt(models.Model):
    """A single-skill practice a student takes from the portal catalog: one whole
    Listening or Reading test (auto-scored instantly), or one Writing prompt
    (AI-scored instantly). The first attempt in each skill is free; the rest need
    Pro. Separate from the graded MockExam flow — results are immediate here."""

    class Skill(models.TextChoices):
        LISTENING = "listening", "Listening"
        READING = "reading", "Reading"
        WRITING = "writing", "Writing"

    class ExamType(models.TextChoices):
        IELTS = "ielts", "IELTS"
        CEFR = "cefr", "CEFR Multi-level"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="skill_attempts")
    exam_type = models.CharField(
        max_length=10, choices=ExamType.choices, default=ExamType.IELTS, blank=True
    )
    skill = models.CharField(max_length=10, choices=Skill.choices)
    listening_test = models.ForeignKey(
        "listening.ListeningTest", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reading_test = models.ForeignKey(
        "reading.ReadingTest", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    writing_prompt = models.ForeignKey(
        WritingPrompt, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    answers = models.JSONField(default=dict, blank=True)
    task1_text = models.TextField(blank=True)
    task2_text = models.TextField(blank=True)
    score = models.IntegerField(null=True, blank=True)
    total = models.IntegerField(null=True, blank=True)
    band = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    cefr_score = models.IntegerField(null=True, blank=True, help_text="Points out of 75 for CEFR.")
    cefr_level = models.CharField(max_length=10, blank=True, help_text="B1, B2, C1 for CEFR.")
    ai_feedback = models.TextField(blank=True)
    ai_detail = models.JSONField(default=dict, blank=True)
    completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.get_skill_display()} practice"

    @property
    def source(self):
        return self.listening_test or self.reading_test or self.writing_prompt

    @property
    def title(self):
        src = self.source
        return src.title if src else self.get_skill_display()


class TelegramAuth(models.Model):
    """One in-flight phone verification. The website creates a row with a random
    `token` and deep-links the user to the bot with it; the bot fills in the
    verified phone and Telegram id and flips `verified`; the website polls the
    token and logs the person in. Rows are short-lived (a cleanup deletes old
    ones)."""

    token = models.CharField(max_length=64, unique=True)
    telegram_id = models.BigIntegerField(null=True, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    full_name = models.CharField(max_length=200, blank=True)
    verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.token[:8]}… {'verified' if self.verified else 'pending'}"


class ExamSession(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="sessions")
    mock_exam = models.ForeignKey(MockExam, on_delete=models.CASCADE, related_name="sessions")
    sitting = models.ForeignKey(
        Sitting, on_delete=models.SET_NULL, null=True, blank=True, related_name="sessions"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.IN_PROGRESS
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    results_published = models.BooleanField(
        default=False,
        verbose_name="Results published",
        help_text="When on, the student sees their bands on their results page.",
    )

    speaking_band = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        verbose_name="Speaking band",
        help_text="Band 0–9 in half steps (e.g. 6.5). Leave blank if not examined.",
    )

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.mock_exam.title}"

    @property
    def listening_band(self):
        result = getattr(self, "listening_result", None)
        return bands.raw_to_band(result.score, bands.LISTENING) if result else None

    @property
    def reading_band(self):
        result = getattr(self, "reading_result", None)
        return bands.raw_to_band(result.score, bands.READING) if result else None

    @property
    def writing_band(self):
        result = getattr(self, "writing_result", None)
        return result.band if result else None

    @property
    def overall_band(self):
        """Only meaningful once all four skills are in — see bands.overall_band."""
        return bands.overall_band(
            self.listening_band, self.reading_band, self.writing_band, self.speaking_band
        )

    @property
    def bands_by_skill(self):
        """Every skill's band keyed by name; a value is None until that skill is
        marked. Speaking is a Decimal, the rest floats — callers coerce."""
        return {
            "Listening": self.listening_band,
            "Reading": self.reading_band,
            "Writing": self.writing_band,
            "Speaking": None if self.speaking_band is None else float(self.speaking_band),
        }

    @property
    def provisional_average(self):
        """Mean of whatever skills are marked so far — the number to rank by
        before all four are in. None only when nothing is marked at all."""
        got = [b for b in self.bands_by_skill.values() if b is not None]
        if not got:
            return None
        return sum(got) / len(got)

    @property
    def is_cefr(self):
        return getattr(self.mock_exam, "exam_type", "ielts") == "cefr"

    @property
    def cefr_listening_score(self):
        from .services import cefr_bands
        result = getattr(self, "listening_result", None)
        return cefr_bands.raw_to_cefr_score(result.score, 35) if result else None

    @property
    def cefr_reading_score(self):
        from .services import cefr_bands
        result = getattr(self, "reading_result", None)
        return cefr_bands.raw_to_cefr_score(result.score, 35) if result else None

    @property
    def cefr_writing_score(self):
        result = getattr(self, "writing_result", None)
        if not result:
            return None
        if result.cefr_score is not None:
            return result.cefr_score
        if result.band is not None:
            from .services import cefr_bands
            return cefr_bands.band_to_cefr_score(result.band)
        return None

    @property
    def cefr_speaking_score(self):
        if self.speaking_band is None:
            return None
        from .services import cefr_bands
        return cefr_bands.band_to_cefr_score(float(self.speaking_band))

    @property
    def cefr_overall_score(self):
        scores = [
            s for s in (
                self.cefr_listening_score,
                self.cefr_reading_score,
                self.cefr_writing_score,
                self.cefr_speaking_score,
            ) if s is not None
        ]
        if not scores:
            return None
        return round(sum(scores) / len(scores))

    @property
    def cefr_overall_level(self):
        if self.cefr_overall_score is None:
            return "—"
        from .services import cefr_bands
        return cefr_bands.score_to_cefr_level(self.cefr_overall_score)


class ListeningResult(models.Model):
    session = models.OneToOneField(
        ExamSession, on_delete=models.CASCADE, related_name="listening_result"
    )
    score = models.IntegerField(help_text="Correct answers, out of 40.")
    answers = models.JSONField(help_text='{"1": "September", "2": "75", ...}')
    tab_switches = models.IntegerField(
        default=0, help_text="Times the student left the test screen (recorded, not penalised automatically)."
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Listening {self.score}/40 — {self.session}"


class ReadingResult(models.Model):
    session = models.OneToOneField(
        ExamSession, on_delete=models.CASCADE, related_name="reading_result"
    )
    score = models.IntegerField(help_text="Correct answers, out of 40.")
    answers = models.JSONField()
    tab_switches = models.IntegerField(default=0)
    submitted_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Reading {self.score}/40 — {self.session}"


class WritingResult(models.Model):
    session = models.OneToOneField(
        ExamSession, on_delete=models.CASCADE, related_name="writing_result"
    )
    task1_text = models.TextField(blank=True)
    task2_text = models.TextField(blank=True)
    task1_word_count = models.IntegerField(default=0)
    task2_word_count = models.IntegerField(default=0)
    tab_switches = models.IntegerField(default=0)
    submitted_at = models.DateTimeField(auto_now_add=True)

    task1_band = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        verbose_name="Task 1 band",
        help_text="Band 0–9 in half steps (e.g. 6.5).",
    )
    task2_band = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        verbose_name="Task 2 band",
        help_text="Band 0–9 in half steps. Counts double towards the writing band.",
    )
    band_override = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        verbose_name="Overall writing band",
        help_text="Leave blank to use the automatic band (T2 counts double). "
                  "Enter a value to set the overall writing band by hand.",
    )

    cefr_score = models.IntegerField(
        null=True, blank=True, verbose_name="CEFR score", help_text="Overall writing score out of 75."
    )
    cefr_level = models.CharField(
        max_length=10, blank=True, verbose_name="CEFR level", help_text="B1, B2, C1."
    )

    ai_task1_band = models.DecimalField(
        max_digits=3, decimal_places=1, null=True, blank=True,
        verbose_name="AI Task 1 band",
    )
    ai_task2_band = models.DecimalField(
        max_digits=3, decimal_places=1, null=True, blank=True,
        verbose_name="AI Task 2 band",
    )
    ai_feedback = models.TextField(blank=True)
    ai_detail = models.JSONField(default=dict, blank=True)
    ai_assessed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Writing — {self.session}"

    @property
    def auto_band(self):
        """The writing band worked out from the two tasks (Task 2 doubles)."""
        return bands.writing_band(self.task1_band, self.task2_band)

    @property
    def band(self):
        """The overall writing band: a manual override if set, otherwise the
        band worked out from the two tasks."""
        if self.band_override is not None:
            return float(self.band_override)
        return self.auto_band


class PracticeDrill(models.Model):
    class Skill(models.TextChoices):
        LISTENING = "listening", "Listening"
        READING = "reading", "Reading"

    class ExamType(models.TextChoices):
        IELTS = "ielts", "IELTS"
        CEFR = "cefr", "CEFR Multi-level"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    exam_type = models.CharField(
        max_length=10, choices=ExamType.choices, default=ExamType.IELTS, blank=True
    )
    password = models.CharField(
        max_length=100,
        blank=True,
        help_text="Optional gate password. Leave blank for an open drill.",
    )
    skill = models.CharField(max_length=20, choices=Skill.choices)
    listening_test = models.ForeignKey(
        "listening.ListeningTest",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="practice_drills",
    )
    reading_test = models.ForeignKey(
        "reading.ReadingTest",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="practice_drills",
    )
    include_parts = models.JSONField(
        default=list,
        blank=True,
        help_text="Which part/section numbers to include, e.g. [3]. Leave empty to include the whole test.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _unique_slug(PracticeDrill, self.title, "practice-drill", self.pk)
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.skill == self.Skill.LISTENING:
            if not self.listening_test_id:
                raise ValidationError({"listening_test": "Required for a Listening drill."})
        elif self.skill == self.Skill.READING:
            if not self.reading_test_id:
                raise ValidationError({"reading_test": "Required for a Reading drill."})

    @property
    def source_test(self):
        return self.listening_test if self.skill == self.Skill.LISTENING else self.reading_test


class PracticeAttempt(models.Model):
    drill = models.ForeignKey(
        PracticeDrill, on_delete=models.CASCADE, related_name="attempts"
    )
    student_name = models.CharField(max_length=200, blank=True)
    score = models.IntegerField(help_text="Correct answers.")
    total = models.IntegerField(help_text="Questions in this drill (may be fewer than 40).")
    answers = models.JSONField()
    tab_switches = models.IntegerField(default=0)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.student_name or 'Anonymous'} — {self.score}/{self.total} ({self.drill.title})"
