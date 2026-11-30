from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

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
from listening.models import ListeningTest
from listening.services.html_generator import generate_html as generate_listening_html
from reading.models import ReadingTest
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
