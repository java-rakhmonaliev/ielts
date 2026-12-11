import json
import sys
import threading

from django.conf import settings
from django.contrib import admin, messages
from django.db import close_old_connections, connection
from django.utils import timezone
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import path, reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from .models import ReadingMapImage, ReadingTest
from .services.extraction import ExtractionError, extract_with_fallback
from .services.html_generator import GenerationError, generate_html
from .services.validation import (
    canonicalize_inline_blanks,
    canonicalize_matching_answers,
    canonicalize_multi_select,
    validate_extracted_data,
)

STATUS_TONES = {
    ReadingTest.Status.DRAFT: "neutral",
    ReadingTest.Status.EXTRACTING: "warn",
    ReadingTest.Status.EXTRACTED: "info",
    ReadingTest.Status.EXTRACTION_FAILED: "danger",
    ReadingTest.Status.GENERATED: "success",
}


def _should_extract_async():
    """Run AI extraction in a background thread on Postgres (production/Railway)
    so Cloudflare/browser HTTP timeouts never kill a 40-100s extraction call.
    Keep tests and local SQLite synchronous to avoid SQLite write locks."""
    if "test" in sys.argv or getattr(settings, "EXTRACTION_SYNC", False):
        return False
    return connection.vendor != "sqlite"


def _ai_provider_ready():
    """True when auto-extraction is enabled and the selected AI provider has a
    key — otherwise it stays off (dev/tests fall back to the manual buttons)."""
    if not getattr(settings, "AUTO_EXTRACT_ON_UPLOAD", False):
        return False
    provider = (getattr(settings, "AI_PROVIDER", "") or "").lower()
    if provider == "claude":
        return bool(getattr(settings, "ANTHROPIC_API_KEY", ""))
    if provider == "gemini":
        return bool(getattr(settings, "GEMINI_API_KEY", ""))
    return False


class ReadingMapImageInline(admin.TabularInline):
    model = ReadingMapImage
    extra = 1
    fields = ("question_range", "image")
    verbose_name = "Diagram / map image"
    verbose_name_plural = "Diagram / map images (upload — no links needed)"


@admin.register(ReadingTest)
class ReadingTestAdmin(admin.ModelAdmin):
    help_intro = """
        <b>Reading tests</b> are built from a PDF of the reading paper.
        <b>Steps:</b>
        <ol>
          <li>Add a test — a title, the exam gate <b>password</b>, the reading <b>PDF</b>,
              and the <b>duration</b> (default 60 minutes).</li>
          <li>Open it and click <b>&#9889; Extract &amp; Generate</b> (top-right) — the AI reads the
              PDF into passages and questions.</li>
          <li>If the validator flags a question, fix that block in the extracted data and click
              <b>Generate</b> again.</li>
          <li>Add any diagram / map pictures under <b>Diagram / map images</b> at the bottom.</li>
        </ol>
        When it's ready, attach it to a <b>Mock exam</b>.
    """
    inlines = [ReadingMapImageInline]
    list_display = (
        "title",
        "exam_type",
        "status_badge",
        "question_progress",
        "duration_minutes",
        "published",
    )
    list_filter = ()
    list_editable = ("published",)

    def lookup_allowed(self, lookup, value, *args, **kwargs):
        if lookup in ("exam_type", "exam_type__exact"):
            return True
        return super().lookup_allowed(lookup, value, *args, **kwargs)
    search_fields = ("title", "slug")
    readonly_fields = (
        "slug",
        "status_badge",
        "extracted_data_preview",
        "extraction_error",
        "validation_errors_preview",
        "generated_html_link",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (None, {"fields": ("title", "slug", "exam_type", "password", "raw_pdf", "answer_key_file", "duration_minutes")}),
        (
            "Badge (optional)",
            {
                "classes": ("collapse",),
                "fields": ("brand_name", "brand_telegram_url", "brand_photo_url"),
                "description": "Shown top-left of the generated test. Leave blank to hide it entirely.",
            },
        ),
        (
            "AI extraction",
            {
                "fields": (
                    "status_badge",
                    "extracted_data_preview",
                    "extraction_error",
                    "validation_errors_preview",
                )
            },
        ),
        ("Output", {"fields": ("generated_html_link",)}),
        ("Timestamps", {"classes": ("collapse",), "fields": ("created_at", "updated_at")}),
    )
    change_form_template = "admin/reading/readingtest/change_form.html"
    # Extraction/generation happens automatically on upload (see save_model);
    # the per-object change-form buttons remain for retries and re-generating
    # after a hand-fix. No bulk actions needed.
    actions = ()

    class Media:
        css = {"all": ("listening/admin.css",)}

    # ------------------------------------------------------------------
    # List/detail display helpers
    # ------------------------------------------------------------------
    @admin.display(description="Status")
    def status_badge(self, obj):
        if obj.extraction_stalled:
            return format_html(
                '<span class="wk-pill wk-pill--danger"><span class="wk-pill-dot"></span>{}</span>',
                "Extraction stopped — try again",
            )
        tone = STATUS_TONES.get(obj.status, "neutral")
        return format_html(
            '<span class="wk-pill wk-pill--{}"><span class="wk-pill-dot"></span>{}</span>',
            tone,
            obj.get_status_display(),
        )

    def _total_questions(self, obj):
        if getattr(obj, "exam_type", ReadingTest.ExamType.IELTS) == ReadingTest.ExamType.CEFR:
            return 35
        return settings.READING_TOTAL_QUESTIONS

    @admin.display(description="Questions")
    def question_progress(self, obj):
        total = self._total_questions(obj)
        return f"{obj.question_count} / {total}"

    @admin.display(description="Extracted data")
    def extracted_data_preview(self, obj):
        if not obj.extracted_data:
            return "— run 'Extract with AI' to populate this —"
        pretty = json.dumps(obj.extracted_data, indent=2, ensure_ascii=False)
        return format_html('<pre class="json-preview">{}</pre>', pretty)

    @admin.display(description="Validation")
    def validation_errors_preview(self, obj):
        if obj.validation_errors is None:
            return "— not yet checked —"
        if not obj.validation_errors:
            return format_html(
                '<span class="ok-text">✔ All {} questions accounted for.</span>',
                self._total_questions(obj),
            )
        items = "".join(f"<li>{escape(e)}</li>" for e in obj.validation_errors)
        return format_html('<ul class="validation-errors">{}</ul>', mark_safe(items))

    @admin.display(description="Generated file")
    def generated_html_link(self, obj):
        if not obj.generated_html:
            return "— run 'Generate HTML' after extraction —"
        url = reverse("admin:reading_readingtest_download", args=[obj.pk])
        return format_html(
            '<a href="{}">Download {}</a>',
            url,
            obj.generated_html.name.rsplit("/", 1)[-1],
        )

    # ------------------------------------------------------------------
    # Reset extraction state if a new PDF is uploaded
    # ------------------------------------------------------------------
    def save_related(self, request, form, formsets, change):
        """Uploading or changing a map picture invalidates the generated file.

        Inlines are saved after save_model(), so a new map never went through
        the reset there — the test stayed marked "generated" while its stored
        HTML still had no map in it, which looked exactly like the injection
        being broken. Dropping back to "extracted" makes the next step obvious.
        """
        super().save_related(request, form, formsets, change)
        obj = form.instance
        touched = any(fs.has_changed() for fs in formsets)
        if touched and obj.generated_html:
            obj.generated_html = None
            if obj.status == ReadingTest.Status.GENERATED:
                obj.status = ReadingTest.Status.EXTRACTED
            obj.save(update_fields=["generated_html", "status"])
            self.message_user(
                request,
                "Map images changed — click Generate test to rebuild the file with them.",
                level=messages.WARNING,
            )

    def save_model(self, request, obj, form, change):
        new_source = "raw_pdf" in form.changed_data or "answer_key_file" in form.changed_data
        total_q = self._total_questions(obj)
        if "extracted_data" in form.changed_data and obj.extracted_data:
            # Same conversions for data edited by hand in the admin.
            obj.extracted_data, _ = canonicalize_inline_blanks(
                obj.extracted_data, total_q
            )
            obj.extracted_data, _ = canonicalize_multi_select(obj.extracted_data)
            obj.extracted_data, _ = canonicalize_matching_answers(obj.extracted_data)
        if new_source:
            obj.status = ReadingTest.Status.DRAFT
            obj.extracted_data = None
            obj.extraction_error = ""
            obj.validation_errors = None
            obj.generated_html = None
        elif "exam_type" in form.changed_data and obj.generated_html:
            obj.generated_html = None
            if obj.status == ReadingTest.Status.GENERATED:
                obj.status = ReadingTest.Status.EXTRACTED
        super().save_model(request, obj, form, change)

        # Automatic: a freshly uploaded paper extracts and (if it validates)
        # generates on its own — no manual action. Runs synchronously, which the
        # 300s gunicorn worker timeout covers. Skipped when no AI provider key is
        # configured (dev/tests), so those keep the old manual behaviour.
        if new_source and obj.raw_pdf and _ai_provider_ready():
            self._process(request, obj)

    # ------------------------------------------------------------------
    # Bulk actions (list view) — run synchronously, fine for 1-2 tests
    # ------------------------------------------------------------------
    @admin.action(description="Extract & Generate (one step)")
    def action_process(self, request, queryset):
        for test in queryset:
            self._process(request, test)

    @admin.action(description="Extract with AI only")
    def action_extract_with_ai(self, request, queryset):
        for test in queryset:
            self._extract(request, test)

    @admin.action(description="Generate HTML only")
    def action_generate_html(self, request, queryset):
        for test in queryset:
            self._generate(request, test)

    # ------------------------------------------------------------------
    # Per-object views wired up as extra admin URLs, used by the buttons
    # on the change form (see change_form_template above).
    # ------------------------------------------------------------------
    def get_urls(self):
        custom = [
            path(
                "<int:pk>/process/",
                self.admin_site.admin_view(self.process_view),
                name="reading_readingtest_process",
            ),
            path(
                "<int:pk>/extract/",
                self.admin_site.admin_view(self.extract_view),
                name="reading_readingtest_extract",
            ),
            path(
                "<int:pk>/generate/",
                self.admin_site.admin_view(self.generate_view),
                name="reading_readingtest_generate",
            ),
            path(
                "<int:pk>/download/",
                self.admin_site.admin_view(self.download_view),
                name="reading_readingtest_download",
            ),
        ]
        return custom + super().get_urls()

    def process_view(self, request, pk):
        test = self.get_object(request, pk)
        if test is None:
            raise Http404
        if request.method == "POST":
            self._process(request, test)
        return redirect("admin:reading_readingtest_change", pk)

    def extract_view(self, request, pk):
        test = self.get_object(request, pk)
        if test is None:
            raise Http404
        if request.method == "POST":
            self._extract(request, test)
        return redirect("admin:reading_readingtest_change", pk)

    def generate_view(self, request, pk):
        test = self.get_object(request, pk)
        if test is None:
            raise Http404
        if request.method == "POST":
            self._generate(request, test)
        return redirect("admin:reading_readingtest_change", pk)

    def download_view(self, request, pk):
        test = self.get_object(request, pk)
        if test is None or not test.generated_html:
            raise Http404
        try:
            fh = test.generated_html.open("rb")
        except (FileNotFoundError, OSError):
            self.message_user(
                request,
                f"{test}: the generated HTML file is missing from server storage — click 'Generate test' to rebuild it.",
                level=messages.ERROR,
            )
            return redirect("admin:reading_readingtest_change", pk)
        filename = test.generated_html.name.rsplit("/", 1)[-1]
        response = FileResponse(
            fh,
            as_attachment=True,
            filename=filename,
        )
        # The download URL is the same every time, but the file behind it is
        # replaced on each Generate. Without this the browser can hand back the
        # previously downloaded version, which looks like Generate did nothing.
        response["Cache-Control"] = "no-store, max-age=0"
        return response

    # ------------------------------------------------------------------
    # Extraction — non-blocking background thread on Postgres (Railway)
    # so Cloudflare never hits 524 timeout; synchronous on SQLite / tests.
    # ------------------------------------------------------------------
    def _read_source_files(self, test):
        if not test.raw_pdf:
            raise ExtractionError("no PDF uploaded.")
        try:
            with test.raw_pdf.open("rb") as f:
                pdf_bytes = f.read()
        except (FileNotFoundError, OSError) as exc:
            raise ExtractionError(
                "The uploaded PDF file is missing from server storage (mount a persistent Volume at /app/media on Railway so uploads survive redeploys). Please re-upload the PDF and try again."
            ) from exc
        key_bytes, key_name = None, ""
        if test.answer_key_file:
            try:
                with test.answer_key_file.open("rb") as f:
                    key_bytes = f.read()
                key_name = test.answer_key_file.name
            except (FileNotFoundError, OSError) as exc:
                raise ExtractionError(
                    "The uploaded answer key file is missing from server storage. Please re-upload it (or clear the field) and try again."
                ) from exc
        return pdf_bytes, key_bytes, key_name

    def _run_extraction_job(self, test_pk, pdf_bytes, key_bytes, key_name, auto_generate=False):
        close_old_connections()
        try:
            test = ReadingTest.objects.get(pk=test_pk)
            try:
                data = extract_with_fallback(
                    pdf_bytes,
                    answer_key_bytes=key_bytes,
                    answer_key_name=key_name,
                    exam_type=test.exam_type or ReadingTest.ExamType.IELTS,
                )
                total_q = self._total_questions(test)
                data, _recovered = canonicalize_inline_blanks(data, total_q)
                data, _merged = canonicalize_multi_select(data)
                data, _relettered = canonicalize_matching_answers(data)
                errors = validate_extracted_data(data, total_q)
            except ExtractionError as exc:
                test.status = ReadingTest.Status.EXTRACTION_FAILED
                test.extraction_error = str(exc)
                test.save(update_fields=["status", "extraction_error"])
                return ("error", f"{test}: extraction failed — {exc}")
            except Exception as exc:  # noqa: BLE001 — never leave row stuck in EXTRACTING
                test.status = ReadingTest.Status.EXTRACTION_FAILED
                test.extraction_error = f"{type(exc).__name__}: {exc}"
                test.save(update_fields=["status", "extraction_error"])
                return ("error", f"{test}: unexpected extraction error — {type(exc).__name__}: {exc}")

            test.extracted_data = data
            test.validation_errors = errors
            test.extraction_error = ""
            test.status = ReadingTest.Status.EXTRACTED
            test.save(update_fields=["extracted_data", "validation_errors", "extraction_error", "status"])

            if errors:
                return (
                    "warning",
                    f"{test}: extracted, but {len(errors)} validation issue(s) need fixing before you generate the HTML.",
                )

            if auto_generate:
                try:
                    html = generate_html(test)
                except GenerationError as exc:
                    return ("error", f"{test}: extracted cleanly, but HTML generation failed — {exc}")
                filename = f"{test.slug}.html"
                test.generated_html.save(filename, ContentFile(html.encode("utf-8")), save=False)
                test.status = ReadingTest.Status.GENERATED
                test.save(update_fields=["generated_html", "status"])
                return ("success", f"{test}: extracted and HTML generated — {total_q} questions ready.")

            return ("success", f"{test}: extracted and validated — {total_q} questions all accounted for.")
        finally:
            close_old_connections()

    def _start_extraction(self, request, test, auto_generate=False):
        try:
            pdf_bytes, key_bytes, key_name = self._read_source_files(test)
        except ExtractionError as exc:
            test.status = ReadingTest.Status.EXTRACTION_FAILED
            test.extraction_error = str(exc)
            test.save(update_fields=["status", "extraction_error"])
            self.message_user(request, f"{test}: extraction failed — {exc}", level=messages.ERROR)
            return

        test.status = ReadingTest.Status.EXTRACTING
        test.extraction_started_at = timezone.now()
        test.extraction_error = ""
        test.save(update_fields=["status", "extraction_started_at", "extraction_error"])

        if _should_extract_async():
            t = threading.Thread(
                target=self._run_extraction_job,
                args=(test.pk, pdf_bytes, key_bytes, key_name, auto_generate),
                daemon=True,
                name=f"reading-extract-{test.pk}",
            )
            t.start()
            self.message_user(
                request,
                f"{test}: extraction started in the background — this page will refresh automatically once it finishes.",
                level=messages.INFO,
            )
            return

        level_name, msg = self._run_extraction_job(
            test.pk, pdf_bytes, key_bytes, key_name, auto_generate=auto_generate
        )
        level_map = {
            "error": messages.ERROR,
            "warning": messages.WARNING,
            "success": messages.SUCCESS,
        }
        self.message_user(request, msg, level=level_map.get(level_name, messages.INFO))

    def _extract(self, request, test):
        self._start_extraction(request, test, auto_generate=False)

    def _process(self, request, test):
        """One click: extract, and if it validates cleanly, generate the HTML
        immediately."""
        self._start_extraction(request, test, auto_generate=True)

    def _generate(self, request, test):
        if not test.extracted_data:
            self.message_user(
                request,
                f"{test}: nothing to generate — run 'Extract with AI' first.",
                level=messages.ERROR,
            )
            return
        if test.validation_errors:
            self.message_user(
                request,
                f"{test}: fix the {len(test.validation_errors)} validation issue(s) in extracted_data before generating.",
                level=messages.ERROR,
            )
            return

        try:
            html = generate_html(test, request=request)
        except GenerationError as exc:
            self.message_user(request, f"{test}: {exc}", level=messages.ERROR)
            return

        filename = f"{test.slug}.html"
        test.generated_html.save(filename, ContentFile(html.encode("utf-8")), save=False)
        test.status = ReadingTest.Status.GENERATED
        test.save(update_fields=["generated_html", "status"])
        self.message_user(request, f"{test}: HTML generated.", level=messages.SUCCESS)