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
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.full_name


class WritingPrompt(models.Model):
    title = models.CharField(max_length=200)
    task1_question = models.TextField(
        help_text="Task 1 prompt (e.g. describe the chart/process/map)."
    )
    task1_image = models.FileField(
        upload_to="writing_task1/%Y/%m/",
        blank=True,
        null=True,
        help_text="Optional image for Task 1 (chart/graph/diagram/map). Uploaded — no link needed.",
    )
    task2_question = models.TextField(help_text="Task 2 essay prompt.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class MockExam(models.Model):
    """A strict, full mock exam. All three skills required; results hidden from
    the student and reviewed in admin."""

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    password = models.CharField(
        max_length=100,
        help_text="Exam code the student enters on the home page to begin.",
    )
    listening_test = models.ForeignKey(
        "listening.ListeningTest", on_delete=models.PROTECT, related_name="mock_exams"
    )
    reading_test = models.ForeignKey(
        "reading.ReadingTest", on_delete=models.PROTECT, related_name="mock_exams"
    )
    writing_prompt = models.ForeignKey(
        WritingPrompt, on_delete=models.PROTECT, related_name="mock_exams"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _unique_slug(MockExam, self.title, "mock-exam", self.pk)
        super().save(*args, **kwargs)


class ExamSession(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="sessions")
    mock_exam = models.ForeignKey(MockExam, on_delete=models.CASCADE, related_name="sessions")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.IN_PROGRESS
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Speaking is examined face to face, so there is nothing to auto-mark — the
    # instructor types the band in and it joins the other three for the overall.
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

    # -- Bands ------------------------------------------------------------
    # Raw Listening/Reading marks are stored; bands are derived so a change to
    # the conversion table never leaves stale numbers in the database.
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

    # Writing can't be auto-marked — the instructor reads each task and enters a
    # band. The combined writing band is derived from the two (Task 2 doubles).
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
    # Normally the writing band is the T1/T2 formula, but an examiner may want to
    # set it by hand (rounding judgement, a re-mark). A value here wins.
    band_override = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        verbose_name="Overall writing band",
        help_text="Leave blank to use the automatic band (T2 counts double). "
                  "Enter a value to set the overall writing band by hand.",
    )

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


# ---------------------------------------------------------------------------
# Practice drills — single skill, optional single part/section, immediate
# results. Deliberately a separate model tree so MockExam stays strictly the
# full-mock product.
# ---------------------------------------------------------------------------
class PracticeDrill(models.Model):
    class Skill(models.TextChoices):
        LISTENING = "listening", "Listening"
        READING = "reading", "Reading"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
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
