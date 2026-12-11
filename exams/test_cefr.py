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
    Sitting,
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


class AdminCleanlinessTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username="studio_admin", email="admin@example.com", password="pw-secret-123"
        )
        self.client.force_login(self.admin_user)

    def test_studio_hub_renders_cleanly_without_empty_raw_tables(self):
        resp = self.client.get(reverse("admin:index"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn("Show Standard Database Tables", body)
        self.assertIn("Content Library", body)
        self.assertIn("wk-matrix", body)
        self.assertIn("wk-cmdk", body)
        self.assertIn("?exam_type=cefr", body)

    def test_exam_type_changelists_hide_clunky_filter_sidebar_and_support_track_tabs(self):
        urls = [
            reverse("admin:listening_listeningtest_changelist"),
            reverse("admin:reading_readingtest_changelist"),
            reverse("admin:exams_mockexam_changelist"),
            reverse("admin:exams_writingprompt_changelist"),
            reverse("admin:exams_practicedrill_changelist"),
            reverse("admin:exams_skillattempt_changelist"),
        ]
        for base_url in urls:
            for query in ("", "?exam_type__exact=ielts", "?exam_type__exact=cefr"):
                resp = self.client.get(base_url + query)
                self.assertEqual(resp.status_code, 200, f"Failed for {base_url}{query}")
                body = resp.content.decode()
                self.assertNotIn('id="changelist-filter"', body)
                self.assertIn("wk-track-tabs", body)

    def test_student_changelist_renders_without_django6_format_html_crash(self):
        Student.objects.create(full_name="Regular Candidate", contact="+998901112233")
        Student.objects.create(full_name="Pro Candidate", contact="+998901112234", is_pro=True)
        Student.objects.create(full_name="Full Access Candidate", contact="+998901112235", full_access=True)
        resp = self.client.get(reverse("admin:exams_student_changelist"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Regular Candidate", body)
        self.assertIn("Pro Candidate", body)
        self.assertIn("Full Access Candidate", body)
        self.assertNotIn('id="changelist-filter"', body)

    def test_no_changelist_shows_legacy_right_filter_sidebar(self):
        urls = [
            reverse("admin:exams_sitting_changelist"),
            reverse("admin:exams_examsession_changelist"),
            reverse("admin:auth_user_changelist"),
        ]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed for {url}")
            self.assertNotIn('id="changelist-filter"', resp.content.decode(), f"Filter sidebar leaked on {url}")

    def test_sidebar_hides_removed_models_and_orders_listening_then_reading(self):
        resp = self.client.get(reverse("admin:listening_listeningtest_changelist"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        start = body.index('id="nav-sidebar"')
        nav = body[start:body.index("</nav>", start)]
        self.assertIn("Listening tests", nav)
        self.assertIn("Reading tests", nav)
        self.assertLess(nav.index("Listening tests"), nav.index("Reading tests"))
        for removed in ("Offline exams", "Offline bookings", "Payment requests", "Sittings", "Speaking bookings", "Speaking slots", "Students"):
            self.assertNotIn(removed, nav)

    def test_admin_home_renders_single_exam_studio_heading(self):
        resp = self.client.get(reverse("admin:index"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertEqual(body.count(">Exam Studio<"), 1)

    def test_payment_request_uses_consistent_status_tabs(self):
        base = reverse("admin:exams_paymentrequest_changelist")
        for query in ("", "?status__exact=review", "?status__exact=approved"):
            resp = self.client.get(base + query)
            self.assertEqual(resp.status_code, 200, f"Failed for {base}{query}")
            body = resp.content.decode()
            self.assertIn("wk-track-tabs", body)
            self.assertNotIn('id="changelist-filter"', body)

    def test_auto_recorded_models_hide_manual_add_button(self):
        urls = [
            reverse("admin:exams_examsession_changelist"),
            reverse("admin:exams_skillattempt_changelist"),
            reverse("admin:exams_paymentrequest_changelist"),
        ]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed for {url}")
            self.assertNotIn(f'href="{url}add/"', resp.content.decode(), f"Unexpected Add link on {url}")

    def test_reextract_with_missing_pdf_shows_error_instead_of_500(self):
        lt = ListeningTest.objects.create(
            title="Missing PDF Test",
            password="",
            raw_pdf="listening_pdfs/2026/12/does_not_exist.pdf",
        )
        resp = self.client.post(reverse("admin:listening_listeningtest_extract", args=[lt.pk]), follow=True)
        self.assertEqual(resp.status_code, 200)
        lt.refresh_from_db()
        self.assertEqual(lt.status, ListeningTest.Status.EXTRACTION_FAILED)
        self.assertIn("missing from server storage", lt.extraction_error)


class SittingLobbyTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username="goat_teacher", email="teacher@example.com", password="pw-secret-123"
        )
        l_test = ListeningTest.objects.create(
            title="Lobby L",
            password="",
            extracted_data={
                "parts": [{"part_number": 1, "blocks": [{"type": "mcq", "questions": [{"num": 1, "stem": "Q1", "options": ["a", "b"]}]}]}],
                "answer_key": {"1": "a"},
            },
        )
        r_test = ReadingTest.objects.create(
            title="Lobby R",
            password="",
            extracted_data={
                "passages": [{"passage_number": 1, "title": "P1", "paragraphs": ["Hello"], "blocks": []}],
                "answer_key": {},
            },
        )
        self.mock = MockExam.objects.create(
            title="Saturday Mock",
            password="MOCK2026",
            wait_for_teacher=True,
            listening_test=l_test,
            reading_test=r_test,
        )
        self.sitting = Sitting.objects.create(
            mock_exam=self.mock,
            name="Group A",
            code="GOAT2026",
            wait_for_teacher=True,
        )

    def test_mock_exam_code_shows_goat_teacher_overlay_without_any_sitting(self):
        student_client = self.client_class()
        admin_client = self.client_class()
        admin_client.force_login(self.admin_user)

        # 1. Student enters MockExam code directly (no Sitting needed!)
        r = student_client.post(reverse("exams:home"), {"exam_code": "MOCK2026"})
        self.assertRedirects(r, reverse("exams:start"))
        r = student_client.post(reverse("exams:start"), {"full_name": "Madina Alieva", "consent": "on"})
        session = ExamSession.objects.get()
        self.assertIsNone(session.sitting)
        self.assertRedirects(r, reverse("exams:listening", args=[session.id]))

        listen_wait = student_client.get(reverse("exams:listening", args=[session.id]))
        self.assertEqual(listen_wait.status_code, 200)
        body = listen_wait.content.decode()
        self.assertIn("Wait for GOAT teacher to start", body)
        self.assertIn('"waitForTeacher": true', body)
        self.assertIn('"teacherControlled": true', body)

        # 2. Skipping to Reading redirects back while waiting
        skip = student_client.get(reverse("exams:reading", args=[session.id]))
        self.assertRedirects(skip, reverse("exams:listening", args=[session.id]), fetch_redirect_response=False)

        # 3. Teacher sees student on MockExam Control Room & Studio Home, then starts mock
        home = admin_client.get(reverse("admin:index"))
        self.assertContains(home, "Live Mock Control")
        self.assertContains(home, "MOCK2026")

        ctrl = admin_client.get(reverse("admin:exams_mockexam_control", args=[self.mock.pk]))
        self.assertEqual(ctrl.status_code, 200)
        self.assertContains(ctrl, "Start Mock Now")
        self.assertContains(ctrl, "Madina Alieva")

        roster = admin_client.get(reverse("admin:exams_mockexam_status", args=[self.mock.pk])).json()
        self.assertTrue(roster["is_waiting"])
        self.assertEqual(roster["count"], 1)

        start_resp = admin_client.post(reverse("admin:exams_mockexam_start_now", args=[self.mock.pk]))
        self.assertRedirects(start_resp, reverse("admin:exams_mockexam_control", args=[self.mock.pk]))

        # 4. Student polling immediately flips to started=True
        status_after = student_client.get(reverse("exams:waiting_status", args=[session.id])).json()
        self.assertTrue(status_after["started"])
        listen_live = student_client.get(reverse("exams:listening", args=[session.id]))
        self.assertIn('"waitForTeacher": false', listen_live.content.decode())

    def test_student_waits_for_goat_teacher_until_admin_starts_mock(self):
        student_client = self.client_class()
        admin_client = self.client_class()
        admin_client.force_login(self.admin_user)

        # 1. Student enters code and name -> lands directly on Listening with full-screen teacher overlay
        r = student_client.post(reverse("exams:home"), {"exam_code": "GOAT2026"})
        self.assertRedirects(r, reverse("exams:start"))
        r = student_client.post(reverse("exams:start"), {"full_name": "Dilshod Karimov", "consent": "on"})
        session = ExamSession.objects.get()
        self.assertRedirects(r, reverse("exams:listening", args=[session.id]))

        listen_wait = student_client.get(reverse("exams:listening", args=[session.id]))
        self.assertEqual(listen_wait.status_code, 200)
        body = listen_wait.content.decode()
        self.assertIn("Wait for GOAT teacher to start", body)
        self.assertIn('"waitForTeacher": true', body)
        self.assertIn('"teacherControlled": true', body)

        # 2. Skipping ahead to Reading while waiting redirects back to Listening overlay
        skip = student_client.get(reverse("exams:reading", args=[session.id]))
        self.assertRedirects(skip, reverse("exams:listening", args=[session.id]), fetch_redirect_response=False)

        # 3. Student polling reports started=False
        status = student_client.get(reverse("exams:waiting_status", args=[session.id])).json()
        self.assertFalse(status["started"])
        self.assertEqual(status["joined_count"], 1)

        # 4. Teacher sees student in Control Room and clicks Start Mock
        ctrl = admin_client.get(reverse("admin:exams_sitting_control", args=[self.sitting.pk]))
        self.assertEqual(ctrl.status_code, 200)
        self.assertContains(ctrl, "Start Mock Now")
        self.assertContains(ctrl, "Dilshod Karimov")

        roster_json = admin_client.get(reverse("admin:exams_sitting_status", args=[self.sitting.pk])).json()
        self.assertTrue(roster_json["is_waiting"])
        self.assertEqual(roster_json["count"], 1)
        self.assertEqual(roster_json["roster"][0]["name"], "Dilshod Karimov")

        start_resp = admin_client.post(reverse("admin:exams_sitting_start_now", args=[self.sitting.pk]))
        self.assertRedirects(start_resp, reverse("admin:exams_sitting_control", args=[self.sitting.pk]))

        # 5. Student polling now returns started=True, and Listening loads with waitForTeacher=False (auto-starts!)
        status_after = student_client.get(reverse("exams:waiting_status", args=[session.id])).json()
        self.assertTrue(status_after["started"])
        listen_live = student_client.get(reverse("exams:listening", args=[session.id]))
        self.assertEqual(listen_live.status_code, 200)
        self.assertIn('"waitForTeacher": false', listen_live.content.decode())
        self.assertIn('"teacherControlled": true', listen_live.content.decode())
