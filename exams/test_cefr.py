from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from exams.admin import PracticeDrillForm
from exams.models import (
    ExamSession,
    ListeningResult,
    MockExam,
    ReadingResult,
    Student,
    WritingPrompt,
    WritingResult,
)
from exams.services import cefr_bands
from listening.admin import ListeningTestAdmin
from listening.models import ListeningTest
from listening.services.extraction.prompt import build_extraction_prompt as build_listening_prompt
from listening.services.html_generator import generate_html as generate_listening_html
from reading.admin import ReadingTestAdmin
from reading.models import ReadingTest
from reading.services.extraction.prompt import build_extraction_prompt as build_reading_prompt
from reading.services.html_generator import generate_html as generate_reading_html

User = get_user_model()


class CEFRBandsTests(TestCase):
    def test_score_to_cefr_level(self):
        self.assertEqual(cefr_bands.score_to_cefr_level(75), "C1")
        self.assertEqual(cefr_bands.score_to_cefr_level(65), "C1")
        self.assertEqual(cefr_bands.score_to_cefr_level(64), "B2")
        self.assertEqual(cefr_bands.score_to_cefr_level(51), "B2")
        self.assertEqual(cefr_bands.score_to_cefr_level(50), "B1")
        self.assertEqual(cefr_bands.score_to_cefr_level(38), "B1")
        self.assertEqual(cefr_bands.score_to_cefr_level(37), "A2")
        self.assertEqual(cefr_bands.score_to_cefr_level(0), "A2")

    def test_raw_to_cefr_score(self):
        self.assertEqual(cefr_bands.raw_to_cefr_score(35, 35), 75)
        self.assertEqual(cefr_bands.raw_to_cefr_score(0, 35), 0)
        self.assertEqual(cefr_bands.raw_to_cefr_score(None, 35), None)
        # 28 out of 35 is 80% of 75 = 60
        self.assertEqual(cefr_bands.raw_to_cefr_score(28, 35), 60)

    def test_band_to_cefr_score(self):
        self.assertEqual(cefr_bands.band_to_cefr_score(9.0), 75)
        self.assertEqual(cefr_bands.band_to_cefr_score(7.5), 67)
        self.assertEqual(cefr_bands.band_to_cefr_score(6.0), 52)
        self.assertEqual(cefr_bands.band_to_cefr_score(5.0), 42)
        self.assertEqual(cefr_bands.band_to_cefr_score(4.0), 30)

    def test_cefr_overall(self):
        self.assertEqual(cefr_bands.cefr_overall([65, 65, 65, 65]), (65, "C1"))
        self.assertEqual(cefr_bands.cefr_overall([55, 60]), (58, "B2"))
        self.assertEqual(cefr_bands.cefr_overall([]), (None, "—"))


class CEFRExamSessionPropertiesTests(TestCase):
    def setUp(self):
        self.student = Student.objects.create(full_name="Aziz Rahimov")
        self.l_test = ListeningTest.objects.create(
            title="CEFR L1", exam_type="cefr", password="",
            extracted_data={"parts": [], "answer_key": {}},
        )
        self.r_test = ReadingTest.objects.create(
            title="CEFR R1", exam_type="cefr", password="",
            extracted_data={"sections": [], "answer_key": {}},
        )
        self.w_prompt = WritingPrompt.objects.create(
            title="CEFR W1", exam_type="cefr",
            task1_question="Write a letter", task2_question="Write an essay",
        )
        self.mock = MockExam.objects.create(
            title="CEFR Full 1", exam_type="cefr",
            listening_test=self.l_test, reading_test=self.r_test, writing_prompt=self.w_prompt,
        )
        self.session = ExamSession.objects.create(
            student=self.student, mock_exam=self.mock,
        )

    def test_cefr_session_scoring_properties(self):
        self.assertTrue(self.session.is_cefr)

        # Listening 28/35 -> 60 pts
        ListeningResult.objects.create(session=self.session, score=28, answers={})
        # Reading 35/35 -> 75 pts
        ReadingResult.objects.create(session=self.session, score=35, answers={})
        # Writing -> 65 pts
        WritingResult.objects.create(session=self.session, cefr_score=65, cefr_level="C1")

        self.assertEqual(self.session.cefr_listening_score, 60)
        self.assertEqual(self.session.cefr_reading_score, 75)
        self.assertEqual(self.session.cefr_writing_score, 65)

        # Overall: round((60 + 75 + 65) / 3) = round(200 / 3) = 67 -> C1
        self.assertEqual(self.session.cefr_overall_score, 67)
        self.assertEqual(self.session.cefr_overall_level, "C1")


class CEFRTemplateGeneratorsTests(TestCase):
    def test_listening_html_generator_routes_to_cefr(self):
        test = ListeningTest.objects.create(
            title="CEFR Generator Test",
            exam_type="cefr",
            password="",
            extracted_data={
                "parts": [{"part_number": 1, "blocks": [{"type": "mcq", "questions": [{"num": 1, "stem": "Q1", "options": {"A": "a", "B": "b"}}]}]}],
                "answer_key": {"1": "A"},
            },
        )
        html = generate_listening_html(test)
        self.assertIn("CEFR Multi-level", html)
        self.assertIn("Audio repeating — 2nd listening", html)
        self.assertIn('"totalQuestions": 35', html)

    def test_reading_html_generator_routes_to_cefr(self):
        test = ReadingTest.objects.create(
            title="CEFR Generator Test",
            exam_type="cefr",
            password="",
            extracted_data={
                "sections": [{"section_number": 1, "title": "Part 1", "blocks": [{"type": "mcq", "questions": [{"num": 1, "stem": "Q1", "options": {"A": "a", "B": "b"}}]}]}],
                "answer_key": {"1": "A"},
            },
        )
        html = generate_reading_html(test)
        self.assertIn("CEFR Multi-level", html)
        self.assertIn('"totalQuestions": 35', html)


class ExamSwitcherAndDevLoginTests(TestCase):
    def test_exam_switcher_session_persistence(self):
        # Default is ielts
        response = self.client.get(reverse("exams:landing"))
        self.assertEqual(response.status_code, 200)

        # Switch to cefr via query param
        response = self.client.get(reverse("exams:landing") + "?exam=cefr")
        self.assertEqual(self.client.session.get("exam_type"), "cefr")

        # Switch back to ielts
        response = self.client.get(reverse("exams:landing") + "?exam=ielts")
        self.assertEqual(self.client.session.get("exam_type"), "ielts")

    @override_settings(DEBUG=True)
    def test_dev_login_works_in_debug_mode(self):
        response = self.client.get(reverse("exams:dev_login"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.endswith(reverse("exams:dashboard")))
        # Check student was logged in
        user = User.objects.get(username="dev_student")
        self.assertTrue(Student.objects.filter(user=user).exists())

    @override_settings(DEBUG=False)
    def test_dev_login_blocked_in_production(self):
        response = self.client.get(reverse("exams:dev_login"))
        self.assertEqual(response.status_code, 404)


class ProductionMediaServingTests(TestCase):
    def test_media_served_when_debug_false_with_range_support(self):
        with TemporaryDirectory() as tmp:
            with override_settings(DEBUG=False, USE_S3=False, MEDIA_ROOT=tmp):
                audio = SimpleUploadedFile("clip.mp3", b"0123456789abcdef", content_type="audio/mpeg")
                test = ListeningTest.objects.create(
                    title="Prod Audio",
                    exam_type="ielts",
                    password="",
                    audio_file=audio,
                    raw_pdf=SimpleUploadedFile("q.pdf", b"%PDF-1.4", content_type="application/pdf"),
                )
                url = test.audio_file.url

                # Full GET must work even when DEBUG=False
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp["Accept-Ranges"], "bytes")
                self.assertEqual(resp["Access-Control-Allow-Origin"], "*")
                self.assertEqual(b"".join(resp.streaming_content), b"0123456789abcdef")

                # Byte-Range request returns 206 Partial Content for Chrome/Safari <audio>
                r_resp = self.client.get(url, HTTP_RANGE="bytes=2-5")
                self.assertEqual(r_resp.status_code, 206)
                self.assertEqual(r_resp["Content-Range"], "bytes 2-5/16")
                self.assertEqual(b"".join(r_resp.streaming_content), b"2345")


class IELTSVsCEFRSeparationTests(TestCase):
    def test_ielts_listening_clears_plays_twice_and_uses_4_parts(self):
        mp3 = lambda n: SimpleUploadedFile(f"p{n}.mp3", b"mp3data", content_type="audio/mpeg")
        test = ListeningTest(
            title="IELTS 4 Parts",
            exam_type=ListeningTest.ExamType.IELTS,
            audio_plays_twice=True,
            audio_mode=ListeningTest.AudioMode.PER_PART,
            audio_file_part1=mp3(1),
            audio_file_part2=mp3(2),
            audio_file_part3=mp3(3),
            audio_file_part4=mp3(4),
            password="p",
            raw_pdf=SimpleUploadedFile("t.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
        # IELTS per_part should validate cleanly with only 4 parts (no 5/6 needed)
        test.clean()
        test.save()
        self.assertFalse(test.audio_plays_twice)
        payload = test.audio_payload()
        self.assertFalse(payload["plays_twice"])
        self.assertEqual(sorted(payload["part_urls"].keys()), [1, 2, 3, 4])

    def test_cefr_listening_per_part_requires_6_parts(self):
        mp3 = lambda n: SimpleUploadedFile(f"p{n}.mp3", b"mp3data", content_type="audio/mpeg")
        test = ListeningTest(
            title="CEFR Missing Parts",
            exam_type=ListeningTest.ExamType.CEFR,
            audio_mode=ListeningTest.AudioMode.PER_PART,
            audio_file_part1=mp3(1),
            audio_file_part2=mp3(2),
            audio_file_part3=mp3(3),
            audio_file_part4=mp3(4),
            password="p",
            raw_pdf=SimpleUploadedFile("t.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
        with self.assertRaises(ValidationError):
            test.clean()

    def test_admin_total_questions_and_prompts_respect_exam_type(self):
        from django.contrib.admin.sites import AdminSite

        l_admin = ListeningTestAdmin(ListeningTest, AdminSite())
        r_admin = ReadingTestAdmin(ReadingTest, AdminSite())

        l_ielts = ListeningTest(title="L IELTS", exam_type="ielts")
        l_cefr = ListeningTest(title="L CEFR", exam_type="cefr")
        self.assertEqual(l_admin._total_questions(l_ielts), 40)
        self.assertEqual(l_admin._total_questions(l_cefr), 35)

        r_ielts = ReadingTest(title="R IELTS", exam_type="ielts")
        r_cefr = ReadingTest(title="R CEFR", exam_type="cefr")
        self.assertEqual(r_admin._total_questions(r_ielts), 40)
        self.assertEqual(r_admin._total_questions(r_cefr), 35)

        self.assertIn("6 parts", build_listening_prompt(35, exam_type="cefr"))
        self.assertIn("4 parts", build_listening_prompt(40, exam_type="ielts"))
        self.assertIn("5 parts", build_reading_prompt(35, exam_type="cefr"))
        self.assertIn("3 reading passages", build_reading_prompt(40, exam_type="ielts"))

    def test_practice_drill_form_accepts_parts_5_and_6_for_cefr(self):
        l_cefr = ListeningTest.objects.create(
            title="CEFR L Drill", exam_type="cefr", password="",
        )
        form = PracticeDrillForm(data={
            "title": "CEFR Parts 5-6",
            "slug": "cefr-parts-5-6",
            "exam_type": "cefr",
            "skill": "listening",
            "listening_test": l_cefr.pk,
            "include_parts": ["5", "6"],
            "is_active": "on",
        })
        self.assertTrue(form.is_valid(), form.errors)
        drill = form.save()
        self.assertEqual(drill.include_parts, [5, 6])

    def test_generated_listening_html_includes_metadata_preload_and_error_guards(self):
        test = ListeningTest.objects.create(
            title="IELTS Audio Guard Test",
            exam_type="ielts",
            password="",
            audio_file=SimpleUploadedFile("a.mp3", b"mp3", content_type="audio/mpeg"),
            extracted_data={
                "parts": [{"part_number": 1, "blocks": [{"type": "mcq", "questions": [{"num": 1, "stem": "Q1", "options": ["a", "b"]}]}]}],
                "answer_key": {"1": "a"},
            },
        )
        html = generate_listening_html(test)
        self.assertIn('preload="metadata"', html)
        self.assertIn("Audio load timed out", html)
        self.assertIn("No audio file is attached", html)
