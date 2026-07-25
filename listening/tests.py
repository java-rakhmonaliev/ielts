import re
from datetime import timedelta
from unittest.mock import patch
from io import StringIO
from django.core.management import call_command
from django.core.management.base import CommandError

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

from .services.html_generator import GenerationError, generate_html
from .services.validation import (
    canonicalize_matching_answers,
    canonicalize_multi_select,
    validate_extracted_data,
)
from exams.services.scoring import is_correct
from .models import ListeningMapImage, ListeningTest


def _valid_fixture():
    return {
        "parts": [
            {
                "part_number": 1,
                "instructions": "Listen and answer questions 1-4.",
                "blocks": [
                    {
                        "type": "note",
                        "instructions": "Complete the notes below. Write ONE WORD ONLY.",
                        "title": "Aster cottage",
                        "rows": ["Available from {{1}}", "Cost: $ {{2}}"],
                    },
                    {
                        "type": "note",
                        "title": "Perlwinkle Cottage",
                        "rows": ["View of the {{3}} from the bedroom"],
                    },
                    {
                        "type": "mcq",
                        "instructions": "Choose the correct letter, A, B or C.",
                        "title": "Booking",
                        "questions": [
                            {"num": 4, "text": "The deposit is due", "options": ["today", "next week", "on arrival"]}
                        ],
                    },
                ],
            },
            {
                "part_number": 2,
                "instructions": "Listen and answer questions 5-6.",
                "blocks": [
                    {
                        "type": "matching",
                        "instructions": "Label the map below.",
                        "pool": ["A", "B", "C"],
                        "image_url": "",
                        "slots": [{"num": 5, "label": "Stage"}, {"num": 6, "label": "Water Station"}],
                    }
                ],
            },
        ],
        "answer_key": {"1": "September", "2": "835", "3": "river", "4": "on arrival", "5": "B", "6": "C"},
    }


class PdfRenderTests(TestCase):
    """The Claude extractor rasterizes PDF pages to images (halving input cost)
    and falls back to the raw PDF document block if rendering fails."""

    def test_pages_become_image_blocks(self):
        import fitz  # PyMuPDF

        from .services.extraction.claude_extractor import _pdf_content_blocks

        doc = fitz.open()
        doc.new_page()
        doc.new_page()
        pdf_bytes = doc.tobytes()
        doc.close()

        blocks = _pdf_content_blocks(pdf_bytes)
        self.assertEqual(len(blocks), 2)
        self.assertTrue(all(b["type"] == "image" for b in blocks))
        self.assertEqual(blocks[0]["source"]["media_type"], "image/png")

    def test_unrenderable_input_falls_back_to_document(self):
        from .services.extraction.claude_extractor import _pdf_content_blocks

        blocks = _pdf_content_blocks(b"not a real pdf")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "document")


class ValidationTests(TestCase):
    def test_valid_fixture_has_no_errors(self):
        self.assertEqual(validate_extracted_data(_valid_fixture(), total_questions=6), [])

    def test_missing_question_is_reported(self):
        data = _valid_fixture()
        data["answer_key"].pop("3")
        del data["parts"][0]["blocks"][1]  # drop the block containing question 3
        errors = validate_extracted_data(data, total_questions=6)
        self.assertTrue(any("missing from all blocks" in e and "[3]" in e for e in errors))

    def test_duplicate_question_is_reported(self):
        data = _valid_fixture()
        # Question 4 also appears in the matching block by mistake.
        data["parts"][1]["blocks"][0]["slots"].append({"num": 4, "label": "Duplicate"})
        data["answer_key"]["4"] = "on arrival"
        errors = validate_extracted_data(data, total_questions=6)
        self.assertTrue(any("appears in more than one block" in e for e in errors))

    def test_matching_answer_outside_pool_is_reported(self):
        data = _valid_fixture()
        data["answer_key"]["5"] = "Z"  # not in the block's pool
        errors = validate_extracted_data(data, total_questions=6)
        self.assertTrue(any("not one of this block's pool values" in e for e in errors))

    def test_word_bank_answer_outside_pool_is_reported(self):
        """A note-completion block with a printed word list is answered by
        dragging a pool item in, so an answer outside the pool is unreachable."""
        data = _valid_fixture()
        data["parts"][0]["blocks"][0]["pool"] = ["Monday", "Tuesday", "Friday"]
        data["answer_key"]["1"] = "Sunday"
        errors = validate_extracted_data(data, total_questions=6)
        self.assertTrue(any("not one of this block's pool values" in e for e in errors))

    def test_lettered_word_bank_answer_is_resolved_to_its_word(self):
        """Answer sheets print these as the option letter. Left as a letter it
        would mark every candidate wrong, since they submit the word."""
        data = _valid_fixture()
        data["parts"][0]["blocks"][0]["pool"] = ["Monday", "Tuesday", "Friday"]
        data["answer_key"]["1"] = "C"
        data["answer_key"]["2"] = "A"
        data, fixed = canonicalize_matching_answers(data)
        self.assertEqual(fixed, 2)
        self.assertEqual(data["answer_key"]["1"], "Friday")
        self.assertEqual(data["answer_key"]["2"], "Monday")
        self.assertEqual(validate_extracted_data(data, total_questions=6), [])

    def test_genuine_letter_pool_is_left_alone(self):
        """A map-labelling block's options really are 'A'/'B'/'C', so its
        answers must not be re-read as indexes into themselves."""
        data = _valid_fixture()
        before = data["answer_key"]["5"]
        data, fixed = canonicalize_matching_answers(data)
        self.assertEqual(fixed, 0)
        self.assertEqual(data["answer_key"]["5"], before)

    def test_missing_answer_key_entry_is_reported(self):
        data = _valid_fixture()
        del data["answer_key"]["2"]
        errors = validate_extracted_data(data, total_questions=6)
        self.assertTrue(any("Question 2 has no answer_key entry" in e for e in errors))


class HtmlGenerationTests(TestCase):
    def _build_test(self, **overrides):
        defaults = dict(
            title="Smoke Test",
            password="letmein",
            audio_file=SimpleUploadedFile("audio.mp3", b"fake mp3 bytes", content_type="audio/mpeg"),
            extracted_data=_valid_fixture(),
        )
        defaults.update(overrides)
        test = ListeningTest(**defaults)
        test.slug = test._unique_slug()
        return test

    def test_generate_html_without_extracted_data_raises(self):
        test = self._build_test(extracted_data=None)
        with self.assertRaises(GenerationError):
            generate_html(test)

    def test_generate_html_embeds_test_data(self):
        test = self._build_test()
        html = generate_html(test)

        self.assertIn("<title>Smoke Test", html)
        self.assertIn("letmein", html)
        self.assertIn('"answer_key"', html)
        self.assertIn("Aster cottage", html)
        # No leftover Django template syntax anywhere in the output.
        self.assertNotIn("{%", html)
        self.assertNotIn("{{ ", html)

    def test_answer_key_never_reaches_the_page_in_exam_session_mode(self):
        """A supervised candidate must not be able to read the answers out of
        the page source. The server re-scores from the database, so the browser
        has no need for the key."""
        test = self._build_test()
        session = {"sessionId": 1, "studentName": "A", "submitUrl": "/s", "showResults": False}
        html = generate_html(test, session=session)

        self.assertNotIn('"answer_key"', html)
        # Search the page's own data (the wk-config JSON), not the whole file:
        # the embedded webfont blobs are ~225 KB of base64 that will contain any
        # short digit string by chance, so a raw substring check false-positives.
        # A leaked key would be in this data block, which is what matters.
        config = re.search(
            r'<script id="wk-config"[^>]*>(.*?)</script>', html, re.S
        ).group(1)
        # The gap-fill answers exist only in the key (unlike an MCQ option,
        # which is legitimately visible), so none may survive in the page data.
        for answer in ("September", "835", "river"):
            self.assertNotIn(answer, config)

    def test_fonts_are_embedded_not_fetched_from_google(self):
        """A generated paper must not depend on a third-party font host — a
        blocked or slow request there stalls the styled render at exam start,
        and a downloaded file wouldn't render offline. The fonts ship inside
        the page as data URIs instead."""
        html = generate_html(self._build_test())
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("fonts.gstatic.com", html)
        self.assertIn("@font-face", html)
        self.assertIn("data:font/woff2;base64,", html)

    def test_pooled_questions_answered_by_typing_a_letter_not_dragging(self):
        """Matching / word-list questions used to be answered by dragging, which
        fought with text-highlighting. They're now answered by typing the option
        letter into a gap-fill box (case-insensitive; scoring already reduces any
        answer to its letter), so nothing is draggable and highlighting is free."""
        html = generate_html(self._build_test())
        self.assertIn("blank blank-letter", html)
        self.assertIn("pooled ? letterBlank(qnum)", html)
        self.assertIn("Write the correct letter in each box.", html)
        self.assertNotIn("dropSlotHTML(slot.num", html)

    def test_theme_toggle_replaces_old_three_way_contrast(self):
        """The old bw/wb/yb contrast switch was replaced by a clean Light/Dark
        theme. The page must expose the two-way toggle and carry none of the
        old contrast plumbing (which only restyled a handful of elements)."""
        html = generate_html(self._build_test())
        self.assertIn('data-theme="dark"', html)
        self.assertIn('data-theme="light"', html)
        self.assertIn("theme-toggle-btn", html)
        self.assertIn("body.theme-dark", html)
        for stale in ("contrast-wb", "contrast-yb", "data-contrast", "Yellow on black"):
            self.assertNotIn(stale, html)

    def test_answer_key_kept_for_standalone_and_instant_feedback_modes(self):
        test = self._build_test()
        # Downloaded/standalone file self-scores, so it keeps its key.
        self.assertIn('"answer_key"', generate_html(test))
        # A drill that shows instant feedback opts back in.
        feedback_session = {"sessionId": 1, "submitUrl": "/s", "showResults": True}
        self.assertIn('"answer_key"', generate_html(test, session=feedback_session))

    def test_brand_badge_hidden_when_brand_name_blank(self):
        test = self._build_test(brand_name="")
        html = generate_html(test)
        # The CSS rule for .brand-badge is always in the stylesheet; what
        # matters is that no actual badge element is rendered.
        self.assertNotIn('<a class="brand-badge"', html)

    def test_brand_badge_shown_when_brand_name_set(self):
        test = self._build_test(brand_name="Jasurbek")
        html = generate_html(test)
        self.assertIn('<a class="brand-badge"', html)
        self.assertIn("Jasurbek", html)

    def test_tab_switch_warns_but_never_auto_submits(self):
        # Regression test: leaving the test (visibilitychange -> hidden) must
        # NEVER end the exam. On mobile — and Telegram's WebView especially —
        # screen-lock, calls, and notifications fire that event constantly, and
        # the old instant auto-submit destroyed legitimate sessions. Now the
        # departure is counted and the student is warned on return instead.
        test = self._build_test()
        html = generate_html(test)
        self.assertNotIn('addEventListener("blur"', html)
        self.assertNotIn("requestFullscreen", html)
        self.assertIn('addEventListener("visibilitychange"', html)
        self.assertIn("tabSwitches", html)
        self.assertIn("showTabWarning", html)
        # The visibility handler no longer calls the results/scoring path.
        self.assertNotIn("autoSubmitIfActive", html)

    def test_highlights_persist_across_part_navigation(self):
        # Regression test: content-area's innerHTML is fully replaced on every
        # renderPart() call, which used to wipe out <mark> elements a
        # highlight created. reapplyHighlights() must run after every render.
        test = self._build_test()
        html = generate_html(test)
        self.assertIn("state.highlights", html)
        self.assertIn("function reapplyHighlights(", html)
        self.assertIn("reapplyHighlights(index);", html)

    def test_dragging_a_pool_item_is_not_blocked_by_the_copy_lockout(self):
        """Matching and word-bank answers are given by dragging, so the
        copy/paste lockout must cancel only drags that start outside a pool
        item — blanket-cancelling dragstart makes those questions unanswerable."""
        html = generate_html(self._build_test())
        self.assertNotIn('"dragstart"].forEach', html)
        self.assertIn('closest(".drag-item")', html)

    def test_uploaded_map_image_injected_as_absolute_url(self):
        # Maps are backend uploads now (no pasted links): a ListeningMapImage
        # attached at the matching block's first question number is injected
        # into that block as an absolute URL at generation time.
        from django.test import override_settings

        from .models import ListeningMapImage

        test = ListeningTest.objects.create(
            title="Map Test", password="x",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
            extracted_data=_valid_fixture(),  # matching block covers Q5–6
        )
        ListeningMapImage.objects.create(
            test=test, question_range="5-6",
            image=SimpleUploadedFile("map.png", b"PNGDATA", content_type="image/png"),
        )
        with override_settings(SITE_URL="https://exams.example"):
            html = generate_html(test)
        self.assertIn('"image_url": "https://exams.example/media/listening_maps/', html)

    def test_single_audio_mode_embeds_one_url(self):
        test = self._build_test(audio_mode=ListeningTest.AudioMode.SINGLE)
        html = generate_html(test)
        self.assertIn('"mode": "single"', html)
        self.assertNotIn('<audio id="test-audio" preload="none" src=', html)

    def test_per_part_audio_mode_embeds_four_urls(self):
        test = self._build_test(
            audio_mode=ListeningTest.AudioMode.PER_PART,
            audio_file=None,
            audio_file_part1=SimpleUploadedFile("p1.mp3", b"1", content_type="audio/mpeg"),
            audio_file_part2=SimpleUploadedFile("p2.mp3", b"2", content_type="audio/mpeg"),
            audio_file_part3=SimpleUploadedFile("p3.mp3", b"3", content_type="audio/mpeg"),
            audio_file_part4=SimpleUploadedFile("p4.mp3", b"4", content_type="audio/mpeg"),
        )
        html = generate_html(test)
        self.assertIn('"mode": "per_part"', html)
        self.assertIn("part_urls", html)


class AudioValidationTests(TestCase):
    def test_single_mode_requires_audio_file(self):
        test = ListeningTest(
            title="No audio",
            password="x",
            audio_mode=ListeningTest.AudioMode.SINGLE,
            raw_pdf=SimpleUploadedFile("t.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
        with self.assertRaises(ValidationError):
            test.full_clean()

    def test_per_part_mode_requires_all_four_files(self):
        test = ListeningTest(
            title="Partial audio",
            password="x",
            audio_mode=ListeningTest.AudioMode.PER_PART,
            audio_file_part1=SimpleUploadedFile("p1.mp3", b"1", content_type="audio/mpeg"),
            raw_pdf=SimpleUploadedFile("t.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
        with self.assertRaises(ValidationError):
            test.full_clean()

    def test_per_part_mode_passes_with_all_four_files(self):
        test = ListeningTest(
            title="Full audio",
            password="x",
            audio_mode=ListeningTest.AudioMode.PER_PART,
            audio_file_part1=SimpleUploadedFile("p1.mp3", b"1", content_type="audio/mpeg"),
            audio_file_part2=SimpleUploadedFile("p2.mp3", b"2", content_type="audio/mpeg"),
            audio_file_part3=SimpleUploadedFile("p3.mp3", b"3", content_type="audio/mpeg"),
            audio_file_part4=SimpleUploadedFile("p4.mp3", b"4", content_type="audio/mpeg"),
            raw_pdf=SimpleUploadedFile("t.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
        test.full_clean()  # should not raise


class FakeExtractor:
    """Stands in for GeminiExtractor/ClaudeExtractor in tests — no network calls."""

    def __init__(self, data):
        self._data = data

    def extract(self, pdf_bytes, answer_key_bytes=None, answer_key_name=""):
        return self._data


class AdminActionsTests(TestCase):
    """Exercises the Extract/Generate/Download buttons on the change form,
    the way a real admin session would use them."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin", email="admin@example.com", password="pw12345!"
        )
        self.client.force_login(self.user)
        self.test = ListeningTest.objects.create(
            title="Admin Flow Test",
            password="secret",
            audio_file=SimpleUploadedFile("a.mp3", b"fake mp3 bytes", content_type="audio/mpeg"),
            raw_pdf=SimpleUploadedFile("test.pdf", b"%PDF-1.4 fake content", content_type="application/pdf"),
        )

    def test_extract_view_saves_valid_data_and_marks_extracted(self):
        with patch("listening.admin.get_extractor", return_value=FakeExtractor(_valid_fixture())):
            with patch("listening.admin.settings.LISTENING_TOTAL_QUESTIONS", 6):
                url = reverse("admin:listening_listeningtest_extract", args=[self.test.pk])
                response = self.client.post(url, follow=True)

        self.test.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.test.status, ListeningTest.Status.EXTRACTED)
        self.assertEqual(self.test.validation_errors, [])
        self.assertIsNotNone(self.test.extracted_data)

    def test_extract_view_records_failure_from_provider(self):
        from listening.services.extraction.base import ExtractionError

        class FailingExtractor:
            def extract(self, pdf_bytes, answer_key_bytes=None, answer_key_name=""):
                raise ExtractionError("bad key")

        with patch("listening.admin.get_extractor", return_value=FailingExtractor()):
            url = reverse("admin:listening_listeningtest_extract", args=[self.test.pk])
            self.client.post(url, follow=True)

        self.test.refresh_from_db()
        self.assertEqual(self.test.status, ListeningTest.Status.EXTRACTION_FAILED)
        self.assertIn("bad key", self.test.extraction_error)

    def test_generate_view_requires_extraction_first(self):
        url = reverse("admin:listening_listeningtest_generate", args=[self.test.pk])
        self.client.post(url, follow=True)
        self.test.refresh_from_db()
        self.assertFalse(self.test.generated_html)

    def test_generate_view_blocked_when_validation_errors_present(self):
        self.test.extracted_data = _valid_fixture()
        self.test.validation_errors = ["Question 2 has no answer_key entry."]
        self.test.save()

        url = reverse("admin:listening_listeningtest_generate", args=[self.test.pk])
        self.client.post(url, follow=True)

        self.test.refresh_from_db()
        self.assertFalse(self.test.generated_html)

    def test_full_extract_then_generate_then_download(self):
        with patch("listening.admin.get_extractor", return_value=FakeExtractor(_valid_fixture())):
            with patch("listening.admin.settings.LISTENING_TOTAL_QUESTIONS", 6):
                self.client.post(reverse("admin:listening_listeningtest_extract", args=[self.test.pk]))
                self.client.post(reverse("admin:listening_listeningtest_generate", args=[self.test.pk]))

        self.test.refresh_from_db()
        self.assertEqual(self.test.status, ListeningTest.Status.GENERATED)
        self.assertTrue(self.test.generated_html)

        download_url = reverse("admin:listening_listeningtest_download", args=[self.test.pk])
        response = self.client.get(download_url)
        self.assertEqual(response.status_code, 200)
        content = b"".join(response.streaming_content)
        self.assertIn(b"secret", content)

    def test_reuploading_pdf_resets_extraction_state(self):
        self.test.extracted_data = _valid_fixture()
        self.test.status = ListeningTest.Status.GENERATED
        self.test.save()

        change_url = reverse("admin:listening_listeningtest_change", args=[self.test.pk])
        response = self.client.post(change_url, {
            "title": self.test.title,
            "password": self.test.password,
            "audio_mode": ListeningTest.AudioMode.SINGLE,
            "raw_pdf": SimpleUploadedFile("new.pdf", b"%PDF-1.4 new", content_type="application/pdf"),
            "brand_name": "",
            "brand_telegram_url": "",
            "brand_photo_url": "",
            # Map-image inline management form (empty).
            "map_images-TOTAL_FORMS": "0",
            "map_images-INITIAL_FORMS": "0",
            "map_images-MIN_NUM_FORMS": "0",
            "map_images-MAX_NUM_FORMS": "1000",
            "_save": "Save",
        }, follow=True)

        self.test.refresh_from_db()
        self.assertEqual(self.test.status, ListeningTest.Status.DRAFT)
        self.assertIsNone(self.test.extracted_data)


class TableBlockTests(TestCase):
    """IELTS papers use table completion constantly. A grid flattened into note
    rows loses the column a blank sits in, which is part of the question."""

    def _table_fixture(self):
        return {
            "parts": [{
                "part_number": 1,
                "instructions": "Listen and answer questions 1-3.",
                "blocks": [{
                    "type": "table",
                    "instructions": "Complete the table below.",
                    "title": "Tour prices",
                    "headers": ["Day", "Depart", "Cost"],
                    "rows": [
                        ["Monday", "{{1}}", "$ {{2}}"],
                        ["Tuesday", "09:00", "$ {{3}}"],
                    ],
                }],
            }],
            "answer_key": {"1": "08:30", "2": "45", "3": "60"},
        }

    def test_blanks_in_cells_are_counted_as_questions(self):
        from .services.validation import _question_numbers_in_block
        block = self._table_fixture()["parts"][0]["blocks"][0]
        self.assertEqual(sorted(_question_numbers_in_block("table", block)), [1, 2, 3])

    def test_table_block_validates_cleanly(self):
        self.assertEqual(validate_extracted_data(self._table_fixture(), total_questions=3), [])

    def test_missing_cell_blank_is_reported(self):
        data = self._table_fixture()
        data["parts"][0]["blocks"][0]["rows"][1][2] = "$ 60"  # question 3 loses its blank
        errors = validate_extracted_data(data, total_questions=3)
        self.assertTrue(any("missing from all blocks" in e and "3" in e for e in errors))

    def test_table_renders_as_a_real_table(self):
        test = ListeningTest(
            title="T", password="p",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
            extracted_data=self._table_fixture(),
        )
        test.slug = test._unique_slug()
        html = generate_html(test)
        # The grid is data, rendered client-side, so assert it survives intact.
        self.assertIn('"type": "table"', html.replace('"type":"table"', '"type": "table"'))
        self.assertIn("Depart", html)
        self.assertIn("renderTableBlock", html)


class MapRangeTests(TestCase):
    """A picture covers a span of questions and attaches to the block holding
    them — not only when its number equals the block's first question."""

    def _test_with_map(self, question_range):
        test = ListeningTest.objects.create(
            title=f"Map {question_range}", password="x",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
            extracted_data=_valid_fixture(),  # matching block covers Q5-6
        )
        ListeningMapImage.objects.create(
            test=test, question_range=question_range,
            image=SimpleUploadedFile("m.png", b"PNG", content_type="image/png"),
        )
        with override_settings(SITE_URL="https://exams.example"):
            return generate_html(test)

    def test_range_spanning_the_block_attaches(self):
        self.assertIn('"image_url": "https://exams.example/media/', self._test_with_map("5-6"))

    def test_range_starting_before_the_block_still_attaches(self):
        """The old rule needed an exact match on the block's first question, so
        a range that began a question early silently attached nothing."""
        self.assertIn('"image_url": "https://exams.example/media/', self._test_with_map("4-6"))

    def test_single_number_inside_the_block_attaches(self):
        self.assertIn('"image_url": "https://exams.example/media/', self._test_with_map("6"))

    def test_unrelated_range_does_not_attach(self):
        self.assertNotIn('"image_url": "https://exams.example/media/', self._test_with_map("30-32"))

    def test_unparseable_range_is_rejected(self):
        test = ListeningTest.objects.create(
            title="Bad", password="x",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
        )
        image = ListeningMapImage(test=test, question_range="not a range")
        with self.assertRaises(ValidationError):
            image.clean()


class BulletRenderingTests(TestCase):
    def test_dashed_rows_become_a_real_list(self):
        data = _valid_fixture()
        data["parts"][0]["blocks"][0]["rows"] = [
            "The tour includes:", "- a guide", "- lunch {{1}}", "Meet at {{2}}",
        ]
        test = ListeningTest(
            title="B", password="x",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
            extracted_data=data,
        )
        test.slug = test._unique_slug()
        html = generate_html(test)
        # The rows travel as data and are turned into <ul> in the browser.
        self.assertIn("notes-bullets", html)
        self.assertIn("- a guide", html)


class CreateTeacherCommandTests(TestCase):
    """Django's createsuperuser is interactive, which can't be driven through
    docker exec — this command is how teacher logins get made on the server."""

    def _run(self, *args, **kwargs):
        out = StringIO()
        call_command("create_teacher", *args, stdout=out, **kwargs)
        return out.getvalue()

    def test_creates_a_working_login(self):
        output = self._run("aziza", password="s3cret-pw-value")
        user = get_user_model().objects.get(username="aziza")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.check_password("s3cret-pw-value"))
        # A supplied password must never be echoed back.
        self.assertNotIn("s3cret-pw-value", output)

    def test_generated_password_is_printed_and_works(self):
        output = self._run("bekzod")
        line = [l for l in output.splitlines() if "password:" in l][0]
        password = line.split("password:", 1)[1].strip()
        self.assertGreaterEqual(len(password), 16)
        self.assertTrue(get_user_model().objects.get(username="bekzod").check_password(password))

    def test_duplicate_username_is_refused(self):
        self._run("aziza", password="pw-one-value-x")
        with self.assertRaises(CommandError):
            self._run("aziza", password="pw-two-value-x")

    def test_reset_password_keeps_the_same_account(self):
        self._run("aziza", password="pw-one-value-x")
        original = get_user_model().objects.get(username="aziza")
        self._run("aziza", password="pw-two-value-x", reset_password=True)
        user = get_user_model().objects.get(username="aziza")
        self.assertEqual(user.pk, original.pk)
        self.assertTrue(user.check_password("pw-two-value-x"))

    def test_generated_passwords_are_unique(self):
        from listening.management.commands.create_teacher import generate_password
        self.assertEqual(len({generate_password() for _ in range(200)}), 200)


class LetteredMatchingAnswerTests(TestCase):
    """Answer keys report matching questions by the printed letter. Left as-is
    they fail validation and — because the student submits the option text they
    dragged — would score every one of them wrong."""

    def _data(self, answers, pool=None):
        pool = pool or ["First option.", "Second option.", "Third option."]
        return {
            "parts": [{
                "part_number": 3,
                "blocks": [{
                    "type": "matching", "pool": pool,
                    "slots": [{"num": n, "label": f"L{n}"} for n in sorted(map(int, answers))],
                }],
            }],
            "answer_key": dict(answers),
        }

    def test_letters_become_the_option_text(self):
        data, fixed = canonicalize_matching_answers(self._data({"24": "A", "25": "C"}))
        self.assertEqual(fixed, 2)
        self.assertEqual(data["answer_key"]["24"], "First option.")
        self.assertEqual(data["answer_key"]["25"], "Third option.")

    def test_converted_data_validates_and_scores(self):
        data, _ = canonicalize_matching_answers(self._data({"24": "B"}))
        errors = validate_extracted_data(data, total_questions=24)
        # The pool complaint is gone (other questions are absent from this
        # cut-down fixture, which is not what this test is about).
        self.assertFalse([e for e in errors if "pool values" in e])
        # The student submits the sentence, which must now match.
        self.assertTrue(is_correct("Second option.", data["answer_key"]["24"]))

    def test_letter_pool_for_map_labelling_is_untouched(self):
        """A map block's options genuinely are A/B/C — those must not be
        re-indexed into themselves."""
        data, fixed = canonicalize_matching_answers(
            self._data({"1": "B"}, pool=["A", "B", "C"])
        )
        self.assertEqual(fixed, 0)
        self.assertEqual(data["answer_key"]["1"], "B")

    def test_letter_beyond_the_pool_is_left_for_the_validator(self):
        data, fixed = canonicalize_matching_answers(self._data({"24": "Z"}))
        self.assertEqual(fixed, 0)
        self.assertEqual(data["answer_key"]["24"], "Z")

    def test_option_text_already_correct_is_untouched(self):
        data, fixed = canonicalize_matching_answers(self._data({"24": "Third option."}))
        self.assertEqual(fixed, 0)
        self.assertEqual(data["answer_key"]["24"], "Third option.")


class StalledExtractionTests(TestCase):
    """Extraction runs inside the request, so a deploy or restart mid-run leaves
    the row on "Extracting…" with nothing left to write a final status."""

    def _test(self, **kw):
        return ListeningTest.objects.create(title="S", password="p", **kw)

    def test_fresh_extraction_is_not_stalled(self):
        t = self._test(status=ListeningTest.Status.EXTRACTING,
                       extraction_started_at=timezone.now())
        self.assertFalse(t.extraction_stalled)

    def test_long_running_extraction_is_stalled(self):
        t = self._test(
            status=ListeningTest.Status.EXTRACTING,
            extraction_started_at=timezone.now() - timedelta(minutes=30),
        )
        self.assertTrue(t.extraction_stalled)

    def test_other_statuses_are_never_stalled(self):
        t = self._test(
            status=ListeningTest.Status.EXTRACTED,
            extraction_started_at=timezone.now() - timedelta(hours=9),
        )
        self.assertFalse(t.extraction_stalled)

    def test_missing_timestamp_is_not_treated_as_stalled(self):
        """Rows that predate the timestamp field must not all flip to stalled."""
        t = self._test(status=ListeningTest.Status.EXTRACTING, extraction_started_at=None)
        self.assertFalse(t.extraction_stalled)


class FixAnswerKeysCommandTests(TestCase):
    def test_stale_validation_errors_are_recomputed(self):
        """The stored errors were raised against the old lettered key; leaving
        them behind keeps blocking Generate even though the data is now right."""
        pool = ["First option.", "Second option.", "Third option."]
        data = {
            "parts": [{"part_number": 1, "blocks": [{
                "type": "matching", "pool": pool,
                "slots": [{"num": 1, "label": "a"}],
            }]}],
            "answer_key": {"1": "B"},
        }
        test = ListeningTest.objects.create(
            title="Lettered", password="p", extracted_data=data,
            validation_errors=["Question 1: answer_key value 'B' is not one of this block's pool values."],
            status=ListeningTest.Status.EXTRACTED,
        )
        call_command("fix_answer_keys", "--apply", stdout=StringIO())
        test.refresh_from_db()
        self.assertEqual(test.extracted_data["answer_key"]["1"], "Second option.")
        self.assertFalse([e for e in test.validation_errors if "pool values" in e])

    def test_revalidate_clears_stale_errors_with_no_letters_left(self):
        """A test repaired by an earlier run has no letters to fix, so without
        --revalidate the command skips it and its stale errors keep blocking
        Generate."""
        pool = ["First option.", "Second option."]
        data = {
            "parts": [{"part_number": 1, "blocks": [{
                "type": "matching", "pool": pool,
                "slots": [{"num": 1, "label": "a"}],
            }]}],
            "answer_key": {"1": "Second option."},   # already correct
        }
        test = ListeningTest.objects.create(
            title="AlreadyFixed", password="p", extracted_data=data,
            validation_errors=["stale complaint from an earlier extraction"],
            status=ListeningTest.Status.EXTRACTED,
        )
        # Without --revalidate it is left alone.
        call_command("fix_answer_keys", "--apply", stdout=StringIO())
        test.refresh_from_db()
        self.assertEqual(len(test.validation_errors), 1)

        call_command("fix_answer_keys", "--revalidate", "--apply", stdout=StringIO())
        test.refresh_from_db()
        self.assertNotIn("stale complaint from an earlier extraction", test.validation_errors)

    def test_dry_run_writes_nothing(self):
        pool = ["First option.", "Second option."]
        data = {
            "parts": [{"part_number": 1, "blocks": [{
                "type": "matching", "pool": pool, "slots": [{"num": 1, "label": "a"}],
            }]}],
            "answer_key": {"1": "B"},
        }
        test = ListeningTest.objects.create(
            title="DryRun", password="p", extracted_data=data,
            status=ListeningTest.Status.EXTRACTED,
        )
        call_command("fix_answer_keys", stdout=StringIO())
        test.refresh_from_db()
        self.assertEqual(test.extracted_data["answer_key"]["1"], "B")


class MultiSelectConversionTests(TestCase):
    """A split choose-N (repeated stem, one mcq question per mark) must collapse
    into a single multi_mcq block that scores as a set."""

    def _split_block_test(self):
        data = {
            "parts": [{"part_number": 1, "blocks": [
                {"type": "mcq", "instructions": "Choose TWO letters, A-E.", "title": "Q1 and 2",
                 "questions": [
                    {"num": 1, "text": "In which TWO areas?", "options": ["a", "b", "c", "d", "e"]},
                    {"num": 2, "text": "In which TWO areas?", "options": ["a", "b", "c", "d", "e"]},
                 ]},
                {"type": "mcq", "instructions": "Choose A, B or C.", "questions": [
                    {"num": 3, "text": "Distinct stem", "options": ["a", "b", "c"]},
                ]},
            ]}],
            "answer_key": {"1": "c", "2": "e", "3": "a"},
        }
        return data

    def test_repeated_stem_block_becomes_multi_mcq(self):
        data, merged = canonicalize_multi_select(self._split_block_test())
        self.assertEqual(merged, 1)
        block = data["parts"][0]["blocks"][0]
        self.assertEqual(block["type"], "multi_mcq")
        self.assertEqual(block["nums"], [1, 2])
        self.assertNotIn("questions", block)

    def test_genuine_single_answer_block_is_left_alone(self):
        data, _ = canonicalize_multi_select(self._split_block_test())
        self.assertEqual(data["parts"][0]["blocks"][1]["type"], "mcq")

    def test_merged_block_validates(self):
        data, _ = canonicalize_multi_select(self._split_block_test())
        self.assertEqual(validate_extracted_data(data, total_questions=3), [])

    def test_merged_block_renders_as_checkboxes(self):
        data, _ = canonicalize_multi_select(self._split_block_test())
        test = ListeningTest(
            title="MM", password="p",
            audio_file=SimpleUploadedFile("a.mp3", b"x", content_type="audio/mpeg"),
            extracted_data=data,
        )
        test.slug = test._unique_slug()
        html = generate_html(test)
        self.assertIn('"type": "multi_mcq"', html.replace('"type":"multi_mcq"', '"type": "multi_mcq"'))
        self.assertIn("renderMultiMcqBlock", html)
