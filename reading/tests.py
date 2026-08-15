import json
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import ReadingTest
from .services.html_generator import GenerationError, generate_html
from .services.validation import (
    canonicalize_inline_blanks,
    canonicalize_matching_answers,
    validate_extracted_data,
)


def _valid_fixture():
    return {
        "sections": [
            {
                "section_number": 1,
                "passage_title": "The History of Salt",
                "paragraphs": [
                    {"label": "A", "text": "Salt has been prized since ancient times."},
                    {"label": "B", "text": "It was once used as currency in some regions."},
                ],
                "blocks": [
                    {
                        "type": "mcq",
                        "instructions": "Choose the correct letter, A, B, C or D.",
                        "title": "",
                        "questions": [
                            {"num": 1, "text": "Salt was historically used as", "options": ["food only", "a form of currency", "a building material", "a fuel"]}
                        ],
                    },
                    {
                        "type": "note",
                        "instructions": "Complete the summary below.",
                        "title": "",
                        "rows": ["Salt was once used as a form of {{2}}"],
                    },
                    {
                        "type": "matching",
                        "instructions": "Which paragraph contains the following information?",
                        "title": "",
                        "pool": ["A", "B"],
                        "image_url": "",
                        "slots": [{"num": 3, "label": "a mention of salt as currency"}],
                    },
                ],
            },
            {
                "section_number": 2,
                "passage_title": "Ocean Currents",
                "paragraphs": [{"label": "", "text": "Ocean currents move heat around the globe."}],
                "blocks": [
                    {
                        "type": "mcq",
                        "instructions": "Do the following statements agree with the passage? Write True, False, or Not Given.",
                        "title": "",
                        "questions": [
                            {"num": 4, "text": "Currents redistribute heat.", "options": ["True", "False", "Not Given"]}
                        ],
                    }
                ],
            },
        ],
        "answer_key": {"1": "b", "2": "currency", "3": "B", "4": "a"},
    }


class PdfRenderTests(TestCase):
    """The Claude extractor rasterizes PDF pages to images (halving input cost)
    and falls back to the raw PDF document block if rendering fails."""

    def test_pages_become_image_blocks(self):
        import fitz  # PyMuPDF

        from .services.extraction.claude_extractor import _pdf_content_blocks

        doc = fitz.open()
        doc.new_page()
        pdf_bytes = doc.tobytes()
        doc.close()

        blocks = _pdf_content_blocks(pdf_bytes)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "image")
        self.assertEqual(blocks[0]["source"]["media_type"], "image/png")

    def test_unrenderable_input_falls_back_to_document(self):
        from .services.extraction.claude_extractor import _pdf_content_blocks

        blocks = _pdf_content_blocks(b"not a real pdf")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "document")


class ValidationTests(TestCase):
    def test_valid_fixture_has_no_errors(self):
        self.assertEqual(validate_extracted_data(_valid_fixture(), total_questions=4), [])

    def test_year_heading_in_notes_is_not_read_as_a_question(self):
        # A date heading like "1948 – 1952" in a notes block must not be counted
        # as question 1948 (only the {{N}} tokens are questions).
        data = _valid_fixture()
        note = data["sections"][0]["blocks"][1]
        note["rows"].insert(0, "**1948 – 1952**")
        errors = validate_extracted_data(data, total_questions=4)
        self.assertFalse(any("outside the expected" in e for e in errors), errors)

    def test_missing_question_is_reported(self):
        data = _valid_fixture()
        data["answer_key"].pop("2")
        del data["sections"][0]["blocks"][1]
        errors = validate_extracted_data(data, total_questions=4)
        self.assertTrue(any("missing from all blocks" in e and "[2]" in e for e in errors))

    def test_matching_answer_outside_pool_is_reported(self):
        data = _valid_fixture()
        data["answer_key"]["3"] = "Z"
        errors = validate_extracted_data(data, total_questions=4)
        self.assertTrue(any("not one of this block's pool values" in e for e in errors))

    def test_word_bank_answer_outside_pool_is_reported(self):
        """A summary-completion block with a printed word list is answered by
        dragging a pool item in, so an answer outside the pool is unreachable."""
        data = _valid_fixture()
        note = data["sections"][0]["blocks"][1]
        note["pool"] = ["currency", "fuel", "stone"]
        data["answer_key"]["2"] = "salt"
        errors = validate_extracted_data(data, total_questions=4)
        self.assertTrue(any("not one of this block's pool values" in e for e in errors))

    def test_word_bank_answer_from_pool_is_accepted(self):
        data = _valid_fixture()
        note = data["sections"][0]["blocks"][1]
        note["pool"] = ["currency", "fuel", "stone"]
        data["answer_key"]["2"] = "currency"
        self.assertEqual(validate_extracted_data(data, total_questions=4), [])

    def test_lettered_word_bank_answer_is_resolved_to_its_word(self):
        """Answer sheets print these as the option letter. Left as a letter it
        would mark every candidate wrong, since they submit the word."""
        data = _valid_fixture()
        note = data["sections"][0]["blocks"][1]
        note["pool"] = ["currency", "fuel", "stone"]
        data["answer_key"]["2"] = "B"
        data, fixed = canonicalize_matching_answers(data)
        self.assertEqual(fixed, 1)
        self.assertEqual(data["answer_key"]["2"], "fuel")
        self.assertEqual(validate_extracted_data(data, total_questions=4), [])

    def test_inline_blank_marker_is_recovered_to_a_token(self):
        """The commonest slip: a note blank comes back as the page's printed
        "**6** ……………" instead of a {{6}} token, so it renders as dead dots and
        validation reports it missing. The repair pass converts it."""
        data = {
            "sections": [{
                "section_number": 1,
                "passage_title": "Food",
                "paragraphs": [{"label": "", "text": "x"}],
                "blocks": [{
                    "type": "note",
                    "instructions": "Choose ONE WORD ONLY.",
                    "title": "",
                    "rows": [
                        "**The changes were:**",
                        "- the development of equipment and larger **1** ………………",
                        "- the ability to keep **2** ………… as writing developed",
                    ],
                }],
            }],
            "answer_key": {"1": "population", "2": "records"},
        }
        data, fixed = canonicalize_inline_blanks(data, total_questions=2)
        self.assertEqual(fixed, 2)
        rows = data["sections"][0]["blocks"][0]["rows"]
        self.assertIn("{{1}}", rows[1])
        self.assertNotIn("………", rows[1])
        self.assertNotIn("**1**", rows[1])
        self.assertIn("{{2}}", rows[2])
        self.assertEqual(validate_extracted_data(data, total_questions=2), [])

    def test_multiple_inline_blanks_in_one_summary_row(self):
        data = {
            "sections": [{
                "section_number": 1, "passage_title": "Arts",
                "paragraphs": [{"label": "", "text": "x"}],
                "blocks": [{
                    "type": "note", "instructions": "", "title": "",
                    "rows": ["the relationship between music and **19** ………… , or the **20** ………… business"],
                }],
            }],
            "answer_key": {"19": "movie", "20": "advertising"},
        }
        data, fixed = canonicalize_inline_blanks(data, total_questions=20)
        self.assertEqual(fixed, 2)
        row = data["sections"][0]["blocks"][0]["rows"][0]
        self.assertIn("{{19}}", row)
        self.assertIn("{{20}}", row)

    def test_underscore_leader_and_table_cell_are_recovered(self):
        data = {
            "sections": [{
                "section_number": 1, "passage_title": "T",
                "paragraphs": [{"label": "", "text": "x"}],
                "blocks": [
                    {"type": "note", "instructions": "", "title": "",
                     "rows": ["cans were 11 ____ and hard to break"]},
                    {"type": "table", "instructions": "", "title": "",
                     "headers": ["item", "note"],
                     "rows": [["opener", "replaced the 12 ………"]]},
                ],
            }],
            "answer_key": {"11": "light", "12": "chisel"},
        }
        data, fixed = canonicalize_inline_blanks(data, total_questions=12)
        self.assertEqual(fixed, 2)
        self.assertIn("{{11}}", data["sections"][0]["blocks"][0]["rows"][0])
        self.assertIn("{{12}}", data["sections"][0]["blocks"][1]["rows"][0][1])

    def test_recovery_leaves_prose_numbers_and_existing_tokens_alone(self):
        """A number with no leader after it (a year, a count) is not a blank, and
        a blank already tokenised must not be double-processed."""
        data = {
            "sections": [{
                "section_number": 1, "passage_title": "P",
                "paragraphs": [{"label": "", "text": "x"}],
                "blocks": [{
                    "type": "note", "instructions": "", "title": "",
                    "rows": [
                        "in 1855 a can opener replaced the {{1}} used with a hammer",
                        "more than 150 studies over -18 degrees",
                    ],
                }],
            }],
            "answer_key": {"1": "chisel"},
        }
        data, fixed = canonicalize_inline_blanks(data, total_questions=1)
        self.assertEqual(fixed, 0)
        rows = data["sections"][0]["blocks"][0]["rows"]
        self.assertIn("in 1855", rows[0])
        self.assertIn("150 studies", rows[1])
        self.assertIn("-18 degrees", rows[1])
        self.assertEqual(rows[0].count("{{1}}"), 1)

    def test_duplicate_question_is_reported(self):
        data = _valid_fixture()
        data["sections"][1]["blocks"][0]["questions"].append(
            {"num": 1, "text": "duplicate", "options": ["a", "b"]}
        )
        errors = validate_extracted_data(data, total_questions=4)
        self.assertTrue(any("appears in more than one block" in e for e in errors))


class HtmlGenerationTests(TestCase):
    def _build_test(self, **overrides):
        defaults = dict(
            title="Reading Smoke Test",
            password="letmein",
            extracted_data=_valid_fixture(),
        )
        defaults.update(overrides)
        test = ReadingTest(**defaults)
        test.slug = test._unique_slug()
        return test

    def test_generate_html_without_extracted_data_raises(self):
        test = self._build_test(extracted_data=None)
        with self.assertRaises(GenerationError):
            generate_html(test)

    def test_generate_html_embeds_test_data(self):
        test = self._build_test()
        html = generate_html(test)

        self.assertIn("<title>Reading Smoke Test", html)
        self.assertIn("letmein", html)
        self.assertIn('"answer_key"', html)
        self.assertIn("The History of Salt", html)
        self.assertNotIn("{%", html)
        self.assertNotIn("{{ ", html)

    def test_no_audio_gate_or_fullscreen_in_reading_player(self):
        test = self._build_test()
        html = generate_html(test)
        self.assertNotIn("audio-gate-overlay", html)
        self.assertNotIn("requestFullscreen", html)
        self.assertNotIn('addEventListener("blur"', html)
        self.assertIn('addEventListener("visibilitychange"', html)

    def test_timer_uses_configured_duration(self):
        test = self._build_test(duration_minutes=45)
        html = generate_html(test)
        # The duration travels in the page's JSON config block, so assert the
        # value that arrives rather than the line of JavaScript that reads it.
        blob = re.search(
            r'<script id="wk-config" type="application/json">(.*?)</script>', html, re.S
        ).group(1)
        self.assertEqual(json.loads(blob)["durationMinutes"], 45)

    def test_highlights_persist_across_section_navigation(self):
        test = self._build_test()
        html = generate_html(test)
        self.assertIn("state.highlights", html)
        self.assertIn("function reapplyHighlights(", html)
        self.assertIn("reapplyHighlights(index);", html)

    def test_word_bank_pool_reaches_the_page(self):
        """The printed option box is the only way to answer these questions —
        if the pool doesn't reach the browser the blanks are unanswerable."""
        data = _valid_fixture()
        data["sections"][0]["blocks"][1]["pool"] = ["currency", "fuel", "stone"]
        data["answer_key"]["2"] = "currency"
        html = generate_html(self._build_test(extracted_data=data))
        blob = re.search(r'id="wk-config"[^>]*>(.*?)</script>', html, re.S).group(1)
        block = json.loads(blob)["testData"]["sections"][0]["blocks"][1]
        self.assertEqual(block["pool"], ["currency", "fuel", "stone"])

    def test_dragging_a_pool_item_is_not_blocked_by_the_copy_lockout(self):
        """Matching and word-bank answers are given by dragging, so the
        copy/paste lockout must cancel only drags that start outside a pool
        item — blanket-cancelling dragstart makes those questions unanswerable."""
        html = generate_html(self._build_test())
        self.assertNotIn('"dragstart"].forEach', html)
        self.assertIn('closest(".drag-item")', html)

    def test_pooled_questions_answered_by_typing_a_letter_not_dragging(self):
        """Matching / word-list questions used to be answered by dragging, which
        fought with text-highlighting. They're now answered by typing the option
        letter into a gap-fill box (case-insensitive; scoring already reduces any
        answer to its letter), so nothing is draggable and highlighting is free."""
        html = generate_html(self._build_test())
        # pooled blanks render a letter box, and the matching block builds a
        # non-draggable lettered legend instead of a drag pool.
        self.assertIn("blank blank-letter", html)
        self.assertIn("pooled ? letterBlank(qnum)", html)
        self.assertIn("Write the correct letter in each box.", html)
        # the matching slots no longer render drop targets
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

    def test_uploaded_map_image_injected_as_absolute_url(self):
        from django.test import override_settings

        from .models import ReadingMapImage

        test = ReadingTest.objects.create(
            title="Map Reading", password="x", extracted_data=_valid_fixture(),
        )  # matching block covers Q3
        ReadingMapImage.objects.create(
            test=test, question_range="3",
            image=SimpleUploadedFile("diagram.png", b"PNGDATA", content_type="image/png"),
        )
        with override_settings(SITE_URL="https://exams.example"):
            html = generate_html(test)
        self.assertIn('"image_url": "https://exams.example/media/reading_maps/', html)

    def test_brand_badge_hidden_when_brand_name_blank(self):
        test = self._build_test(brand_name="")
        html = generate_html(test)
        self.assertNotIn('<a class="brand-badge"', html)

    def test_brand_badge_shown_when_brand_name_set(self):
        test = self._build_test(brand_name="Jasurbek")
        html = generate_html(test)
        self.assertIn('<a class="brand-badge"', html)
        self.assertIn("Jasurbek", html)


class FakeExtractor:
    def __init__(self, data):
        self._data = data

    def extract(self, pdf_bytes, answer_key_bytes=None, answer_key_name=""):
        return self._data


class AdminActionsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin2", email="admin2@example.com", password="pw12345!"
        )
        self.client.force_login(self.user)
        self.test = ReadingTest.objects.create(
            title="Admin Flow Reading Test",
            password="secret",
            raw_pdf=SimpleUploadedFile("test.pdf", b"%PDF-1.4 fake content", content_type="application/pdf"),
        )

    def test_extract_view_saves_valid_data_and_marks_extracted(self):
        with patch("reading.admin.extract_with_fallback", return_value=_valid_fixture()):
            with patch("reading.admin.settings.READING_TOTAL_QUESTIONS", 4):
                url = reverse("admin:reading_readingtest_extract", args=[self.test.pk])
                self.client.post(url, follow=True)

        self.test.refresh_from_db()
        self.assertEqual(self.test.status, ReadingTest.Status.EXTRACTED)
        self.assertEqual(self.test.validation_errors, [])

    def test_full_extract_then_generate_then_download(self):
        with patch("reading.admin.extract_with_fallback", return_value=_valid_fixture()):
            with patch("reading.admin.settings.READING_TOTAL_QUESTIONS", 4):
                self.client.post(reverse("admin:reading_readingtest_extract", args=[self.test.pk]))
                self.client.post(reverse("admin:reading_readingtest_generate", args=[self.test.pk]))

        self.test.refresh_from_db()
        self.assertEqual(self.test.status, ReadingTest.Status.GENERATED)
        self.assertTrue(self.test.generated_html)

        download_url = reverse("admin:reading_readingtest_download", args=[self.test.pk])
        response = self.client.get(download_url)
        self.assertEqual(response.status_code, 200)
        content = b"".join(response.streaming_content)
        self.assertIn(b"secret", content)


class ScaledDurationTests(TestCase):
    """A practice drill limited to some passages gets a proportional timer."""

    def _test(self, sections=3, minutes=60):
        from types import SimpleNamespace
        data = {"sections": [{"section_number": i + 1} for i in range(sections)]}
        return SimpleNamespace(extracted_data=data, duration_minutes=minutes), data

    def test_one_passage_is_a_third_of_the_time(self):
        from reading.services.html_generator import _scaled_duration
        test, full = self._test()
        self.assertEqual(_scaled_duration(test, {"sections": full["sections"][:1]}, "sections"), 20)
        self.assertEqual(_scaled_duration(test, {"sections": full["sections"][:2]}, "sections"), 40)

    def test_full_paper_keeps_full_time(self):
        from reading.services.html_generator import _scaled_duration
        test, full = self._test()
        self.assertEqual(_scaled_duration(test, full, "sections"), 60)


class ExtractionFallbackTests(TestCase):
    @override_settings(AI_PROVIDER="claude", ANTHROPIC_API_KEY="x", GEMINI_API_KEY="y")
    def test_falls_back_to_gemini_when_claude_is_blocked(self):
        from reading.services import extraction

        calls = []

        class Fake:
            def __init__(self, provider):
                self.provider = provider

            def extract(self, pdf, **kw):
                calls.append(self.provider)
                if self.provider == "claude":
                    raise extraction.ExtractionError("Output blocked by content filtering policy")
                return {"ok": True, "by": self.provider}

        with patch.object(extraction, "get_extractor", side_effect=lambda provider=None: Fake(provider)):
            data = extraction.extract_with_fallback(b"pdf-bytes")
        self.assertEqual(data["by"], "gemini")          # Claude blocked -> Gemini took over
        self.assertEqual(calls, ["claude", "gemini"])    # primary first, then fallback

    @override_settings(AI_PROVIDER="claude", ANTHROPIC_API_KEY="x", GEMINI_API_KEY="")
    def test_no_fallback_when_other_key_missing(self):
        from reading.services import extraction

        class Fake:
            def __init__(self, provider):
                self.provider = provider

            def extract(self, pdf, **kw):
                raise extraction.ExtractionError("blocked")

        with patch.object(extraction, "get_extractor", side_effect=lambda provider=None: Fake(provider)):
            with self.assertRaises(extraction.ExtractionError):
                extraction.extract_with_fallback(b"pdf-bytes")
