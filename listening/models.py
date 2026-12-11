from datetime import timedelta

import re
from django.core.exceptions import ValidationError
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


class ListeningTest(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft — PDF not extracted yet"
        EXTRACTING = "extracting", "Extracting…"
        EXTRACTED = "extracted", "Extracted — ready to review"
        EXTRACTION_FAILED = "extraction_failed", "Extraction failed"
        GENERATED = "generated", "HTML generated"

    class ExamType(models.TextChoices):
        IELTS = "ielts", "IELTS"
        CEFR = "cefr", "CEFR Multi-level"

    class AudioMode(models.TextChoices):
        SINGLE = "single", "One file for the whole test"
        PER_PART = "per_part", "Separate file for each part"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    exam_type = models.CharField(
        max_length=10,
        choices=ExamType.choices,
        default=ExamType.IELTS,
        blank=True,
        help_text="IELTS (4 parts, 40 Qs, audio plays once) or CEFR Multi-level (6 parts, 35 Qs, audio plays twice).",
    )
    audio_plays_twice = models.BooleanField(
        default=False,
        help_text="Play audio twice (mandatory in CEFR Multi-level). Automatically enabled for CEFR.",
    )
    password = models.CharField(
        max_length=100,
        help_text="Gate password the test taker types in before starting.",
    )
    raw_pdf = models.FileField(upload_to="listening_pdfs/%Y/%m/")

    answer_key_file = models.FileField(
        upload_to="listening_answer_keys/%Y/%m/",
        blank=True,
        null=True,
        verbose_name="Answer key (optional)",
        help_text=(
            "A separate PDF or image of the answer key. Only needed when the "
            "question paper above doesn't already contain the answers — if it "
            "does, leave this blank and the AI will read them from it."
        ),
    )

    audio_mode = models.CharField(
        max_length=10, choices=AudioMode.choices, default=AudioMode.SINGLE
    )
    audio_file = models.FileField(
        upload_to="listening_audio/%Y/%m/",
        blank=True,
        null=True,
        help_text="Used when Audio mode = one file for the whole test.",
    )
    audio_file_part1 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 1"
    )
    audio_file_part2 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 2"
    )
    audio_file_part3 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 3"
    )
    audio_file_part4 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 4"
    )
    audio_file_part5 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 5"
    )
    audio_file_part6 = models.FileField(
        upload_to="listening_audio/%Y/%m/", blank=True, null=True, verbose_name="Audio — Part 6"
    )

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    extracted_data = models.JSONField(
        blank=True,
        null=True,
        help_text="parts + answer_key, written by the AI extraction step.",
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
        if self.exam_type != self.ExamType.CEFR:
            self.audio_plays_twice = False
        if not self.slug:
            self.slug = self._unique_slug()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self.exam_type:
            self.exam_type = self.ExamType.IELTS
        if self.exam_type != self.ExamType.CEFR:
            self.audio_plays_twice = False
        if self.audio_mode == self.AudioMode.SINGLE:
            if not self.audio_file:
                raise ValidationError(
                    {"audio_file": "Required when Audio mode is 'One file for the whole test'."}
                )
        elif self.audio_mode == self.AudioMode.PER_PART:
            num_parts = 6 if self.exam_type == self.ExamType.CEFR else 4
            missing = [
                f"audio_file_part{n}"
                for n in range(1, num_parts + 1)
                if not getattr(self, f"audio_file_part{n}")
            ]
            if missing:
                raise ValidationError(
                    "Audio mode is 'Separate file for each part' — every part's audio file is required "
                    f"(missing: {', '.join(missing)})."
                )

    def _unique_slug(self):
        base = slugify(self.title) or "listening-test"
        slug = base
        counter = 2
        while ListeningTest.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    @property
    def question_count(self):
        if not self.extracted_data:
            return 0
        return len(self.extracted_data.get("answer_key") or {})

    @property
    def part_count(self):
        if not self.extracted_data:
            return 0
        return len(self.extracted_data.get("parts") or [])

    def map_image_urls(self):
        """[(covered question numbers, media url)] for every uploaded picture,
        used by the generator to attach each one to the block it belongs to."""
        if not self.pk:
            return []
        return [(m.numbers(), m.image.url) for m in self.map_images.all() if m.image]

    def audio_payload(self):
        """What the generator embeds for the player: either one URL for the
        whole test, or one URL per part number."""
        num_parts = 6 if self.exam_type == self.ExamType.CEFR else 4
        plays_twice = self.audio_plays_twice or (self.exam_type == self.ExamType.CEFR)
        if self.audio_mode == self.AudioMode.PER_PART:
            return {
                "mode": "per_part",
                "plays_twice": plays_twice,
                "part_urls": {
                    n: (getattr(self, f"audio_file_part{n}").url if getattr(self, f"audio_file_part{n}") else None)
                    for n in range(1, num_parts + 1)
                },
            }
        return {
            "mode": "single",
            "plays_twice": plays_twice,
            "url": self.audio_file.url if self.audio_file else None,
        }


class ListeningMapImage(models.Model):
    """A map/diagram image for a labelling block, uploaded to the backend
    instead of pasting an external link.

    `question_range` is the span of questions the picture covers — "15-20" for a
    map labelling Q15 to Q20, or just "15" for a single question. The image is
    attached to whichever block actually contains those questions, so the range
    doesn't have to start exactly on the block's first question.
    """

    test = models.ForeignKey(
        ListeningTest, on_delete=models.CASCADE, related_name="map_images"
    )
    question_range = models.CharField(
        max_length=20,
        verbose_name="Question(s)",
        help_text='Which questions this picture covers — a range like "15-20", '
                  'or a single number like "15".',
    )
    image = models.FileField(upload_to="listening_maps/%Y/%m/")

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
