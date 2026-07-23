from django.db import models
from django.utils.text import slugify


class ReadingTest(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft — PDF not extracted yet"
        EXTRACTING = "extracting", "Extracting…"
        EXTRACTED = "extracted", "Extracted — ready to review"
        EXTRACTION_FAILED = "extraction_failed", "Extraction failed"
        GENERATED = "generated", "HTML generated"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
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

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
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
        """{'first question number of a matching block': media url} for every
        uploaded diagram/map image, injected by the generator."""
        if not self.pk:
            return {}
        return {m.question_number: m.image.url for m in self.map_images.all() if m.image}


class ReadingMapImage(models.Model):
    """A diagram/map image for a matching block, uploaded to the backend instead
    of pasting an external link. Attached to the matching block whose first
    question number matches `question_number`."""

    test = models.ForeignKey(
        ReadingTest, on_delete=models.CASCADE, related_name="map_images"
    )
    question_number = models.PositiveIntegerField(
        help_text="First question number of the matching/diagram block this image belongs to "
        "(check the extracted data)."
    )
    image = models.FileField(upload_to="reading_maps/%Y/%m/")

    class Meta:
        ordering = ["question_number"]
        unique_together = ("test", "question_number")

    def __str__(self):
        return f"{self.test.title} — image @ Q{self.question_number}"
