from datetime import timedelta

import re
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


def parse_question_range(value):
    """Expand "15-20", "15", or "15, 18-19" into the set of numbers covered.

    Returns an empty set for anything unparseable, which the model's clean()
    turns into a validation error rather than a silently unattached image.
    """
    numbers = set()
    for chunk in str(value or "").replace("\u2013", "-").replace("\u2014", "-").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", chunk)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start <= end:
                numbers.update(range(start, end + 1))
            continue
        if chunk.isdigit():
            numbers.add(int(chunk))
    return numbers


class ReadingTest(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft — PDF not extracted yet"
        EXTRACTING = "extracting", "Extracting…"
        EXTRACTED = "extracted", "Extracted — ready to review"
        EXTRACTION_FAILED = "extraction_failed", "Extraction failed"
        GENERATED = "generated", "HTML generated"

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
        help_text="IELTS (3 passages, 40 Qs) or CEFR Multi-level (5 parts, 35 Qs).",
    )
    password = models.CharField(
        max_length=100,
        help_text="Gate password the test taker types in before starting.",
    )
    raw_pdf = models.FileField(upload_to="reading_pdfs/%Y/%m/")

    answer_key_file = models.FileField(
        upload_to="reading_answer_keys/%Y/%m/",
        blank=True,
        null=True,
        verbose_name="Answer key (optional)",
        help_text=(
            "A separate PDF or image of the answer key. Only needed when the "
            "question paper above doesn't already contain the answers — if it "
            "does, leave this blank and the AI will read them from it."
        ),
    )
    duration_minutes = models.PositiveIntegerField(
        default=60, help_text="Overall countdown timer shown to the test taker, in minutes."
    )

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    extracted_data = models.JSONField(
        blank=True,
        null=True,
        help_text="sections (each with a passage + blocks) + answer_key, written by the AI extraction step.",
    )
    extraction_error = models.TextField(blank=True)
    validation_errors = models.JSONField(blank=True, null=True)

    generated_html = models.FileField(
        upload_to="generated_tests/", blank=True, null=True
    )

    brand_name = models.CharField(
        max_length=80,
        blank=True,
        help_text="Optional badge name shown top-left of the test (e.g. your name/brand). Leave blank to hide the badge.",
    )
    brand_telegram_url = models.URLField(blank=True)
    brand_photo_url = models.URLField(blank=True)

    extraction_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the current extraction began — used to spot one that died.",
    )
    published = models.BooleanField(
        default=False,
        help_text="Show in the student practice catalogue. Off = internal/draft.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


    # Extraction runs synchronously inside the request. If that worker dies —
    # a deploy recreating the container, a restart, a crash — nothing is left to
    # write a final status, so the row sits on "Extracting…" forever and the
    # admin cheerfully says "working on it". Treat a long-running one as dead.
    STALE_EXTRACTION_MINUTES = 15

    @property
    def extraction_stalled(self):
        if self.status != self.Status.EXTRACTING or not self.extraction_started_at:
            return False
        age = timezone.now() - self.extraction_started_at
        return age > timedelta(minutes=self.STALE_EXTRACTION_MINUTES)

    def save(self, *args, **kwargs):
        if not self.exam_type:
            self.exam_type = self.ExamType.IELTS
        if not self.slug:
            self.slug = self._unique_slug()
        super().save(*args, **kwargs)

    def _unique_slug(self):
        base = slugify(self.title) or "reading-test"
        slug = base
        counter = 2
        while ReadingTest.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    @property
    def question_count(self):
        if not self.extracted_data:
            return 0
        return len(self.extracted_data.get("answer_key") or {})

    @property
    def section_count(self):
        if not self.extracted_data:
            return 0
        return len(self.extracted_data.get("sections") or [])

    def map_image_urls(self):
        """[(covered question numbers, media url)] for every uploaded picture,
        used by the generator to attach each one to the block it belongs to."""
        if not self.pk:
            return []
        return [(m.numbers(), m.image.url) for m in self.map_images.all() if m.image]


class ReadingMapImage(models.Model):
    """A map/diagram image for a labelling block, uploaded to the backend
    instead of pasting an external link.

    `question_range` is the span of questions the picture covers — "15-20" for a
    map labelling Q15 to Q20, or just "15" for a single question. The image is
    attached to whichever block actually contains those questions, so the range
    doesn't have to start exactly on the block's first question.
    """

    test = models.ForeignKey(
        ReadingTest, on_delete=models.CASCADE, related_name="map_images"
    )
    question_range = models.CharField(
        max_length=20,
        verbose_name="Question(s)",
        help_text='Which questions this picture covers — a range like "15-20", '
                  'or a single number like "15".',
    )
    image = models.FileField(upload_to="reading_maps/%Y/%m/")

    class Meta:
        ordering = ["id"]
        unique_together = ("test", "question_range")

    def __str__(self):
        return f"{self.test.title} — map @ Q{self.question_range}"

    def numbers(self):
        """Every question number this picture covers."""
        return parse_question_range(self.question_range)

    def clean(self):
        super().clean()
        if not self.numbers():
            raise ValidationError({
                "question_range": 'Use a range like "15-20" or a single number like "15".'
            })
