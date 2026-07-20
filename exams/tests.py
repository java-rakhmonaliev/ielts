import json

from django.test import Client, TestCase
from django.urls import reverse

from listening.models import ListeningTest
from reading.models import ReadingTest

from .models import (
    ExamSession,
    ListeningResult,
    MockExam,
    ReadingResult,
    Student,
    WritingPrompt,
    WritingResult,
)
from .services.scoring import score_answers, word_count

L_DATA = {
    "parts": [
        {"part_number": 1, "instructions": "Listen.", "blocks": [
            {"type": "note", "title": "", "rows": ["A {{1}}", "B {{2}}"]},
            {"type": "mcq", "instructions": "Choose", "questions": [
                {"num": 3, "text": "q", "options": ["x", "y"]}]},
        ]},
    ],
    "answer_key": {"1": "cat", "2": "dog", "3": "a"},
}
R_DATA = {
    "sections": [
        {"section_number": 1, "passage_title": "P", "paragraphs": [{"label": "", "text": "text"}],
         "blocks": [
            {"type": "note", "instructions": "Complete", "title": "", "rows": ["X {{1}}", "Y {{2}}"]},
         ]},
    ],
    "answer_key": {"1": "sun", "2": "moon"},
}


def _make_exam():
    lt = ListeningTest.objects.create(title="L", password="lp", extracted_data=L_DATA)
    rt = ReadingTest.objects.create(title="R", password="rp", extracted_data=R_DATA)
    wp = WritingPrompt.objects.create(title="W", task1_question="Describe the chart.", task2_question="Discuss.")
    return MockExam.objects.create(
        title="Full Mock", password="EXAM2026", listening_test=lt, reading_test=rt, writing_prompt=wp
    )


class ScoringServiceTests(TestCase):
    def test_rescoring_ignores_client_and_matches_key(self):
        # 2 of 3 correct; "The Cat" normalises to "cat".
        answers = {"1": "The Cat ", "2": "wrong", "3": "a"}
        correct, total = score_answers(L_DATA, answers)
        self.assertEqual((correct, total), (2, 3))

    def test_word_count_empty_one_and_150(self):
        self.assertEqual(word_count(""), 0)
        self.assertEqual(word_count("   "), 0)
        self.assertEqual(word_count("hello"), 1)
        self.assertEqual(word_count(" ".join(["word"] * 150)), 150)


class HomeAndPretestTests(TestCase):
    def setUp(self):
        self.exam = _make_exam()

    def test_home_get_ok(self):
        r = self.client.get(reverse("exams:home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Enter your exam code")

    def test_home_rejects_bad_code(self):
        r = self.client.post(reverse("exams:home"), {"exam_code": "nope"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "recognised")

    def test_home_accepts_code_and_redirects_to_start(self):
        r = self.client.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        self.assertRedirects(r, reverse("exams:start"))

    def test_start_without_verified_code_redirects_home(self):
        r = self.client.get(reverse("exams:start"))
        self.assertRedirects(r, reverse("exams:home"))

    def test_start_creates_student_and_session(self):
        self.client.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        r = self.client.post(reverse("exams:start"), {"full_name": "Ali Valiyev", "consent": "on"})
        self.assertEqual(Student.objects.count(), 1)
        session = ExamSession.objects.get()
        self.assertEqual(session.student.full_name, "Ali Valiyev")
        self.assertEqual(session.status, ExamSession.Status.IN_PROGRESS)
        self.assertRedirects(r, reverse("exams:listening", args=[session.id]))

    def test_start_requires_consent(self):
        self.client.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        r = self.client.post(reverse("exams:start"), {"full_name": "Ali"})
        self.assertContains(r, "confirm you understand")
        self.assertEqual(ExamSession.objects.count(), 0)


class FlowTests(TestCase):
    def setUp(self):
        self.exam = _make_exam()
        self.client.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        self.client.post(reverse("exams:start"), {"full_name": "Ali", "consent": "on"})
        self.session = ExamSession.objects.get()

    def test_listening_served_in_session_mode(self):
        r = self.client.get(reverse("exams:listening", args=[self.session.id]))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("const SESSION = {", body)
        self.assertIn("Ali", body)  # student name embedded
        self.assertIn("startTest(SESSION.studentName", body)  # gate bypass wired

    def test_session_ownership_enforced(self):
        other = Client()
        r = other.get(reverse("exams:listening", args=[self.session.id]))
        self.assertEqual(r.status_code, 404)

    def _post(self, part, payload):
        return self.client.post(
            reverse("exams:submit", args=[part]),
            data=json.dumps(payload), content_type="application/json",
        )

    def test_submit_listening_rescored_and_advances(self):
        # Client claims 40, but only 2/3 are actually correct.
        r = self._post("listening", {
            "session_id": self.session.id, "score": 40,
            "answers": {"1": "cat", "2": "dog", "3": "b"}, "tab_switches": 2,
        })
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["next"], reverse("exams:reading", args=[self.session.id]))
        res = ListeningResult.objects.get(session=self.session)
        self.assertEqual(res.score, 2)  # server-recomputed, not 40
        self.assertEqual(res.tab_switches, 2)

    def test_submit_missing_session_id(self):
        r = self._post("listening", {"answers": {}})
        self.assertEqual(r.status_code, 400)

    def test_submit_unowned_session_rejected(self):
        other = Client()
        r = other.post(
            reverse("exams:submit", args=["listening"]),
            data=json.dumps({"session_id": self.session.id, "answers": {}}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 404)

    def test_full_flow_to_done(self):
        self._post("listening", {"session_id": self.session.id, "answers": {"1": "cat"}})
        r = self._post("reading", {"session_id": self.session.id, "answers": {"1": "sun", "2": "moon"}})
        self.assertEqual(r.json()["next"], reverse("exams:writing", args=[self.session.id]))
        self.assertEqual(ReadingResult.objects.get(session=self.session).score, 2)

        # Writing page renders
        w = self.client.get(reverse("exams:writing", args=[self.session.id]))
        self.assertEqual(w.status_code, 200)
        self.assertContains(w, "Describe the chart.")

        r = self._post("writing", {
            "session_id": self.session.id,
            "task1_text": "one two three", "task2_text": "a b",
            "task1_word_count": 999, "task2_word_count": 999,  # client numbers ignored
        })
        self.assertEqual(r.json()["next"], reverse("exams:done", args=[self.session.id]))
        wr = WritingResult.objects.get(session=self.session)
        self.assertEqual(wr.task1_word_count, 3)  # recomputed server-side
        self.assertEqual(wr.task2_word_count, 2)

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, ExamSession.Status.COMPLETED)
        self.assertIsNotNone(self.session.completed_at)

        d = self.client.get(reverse("exams:done", args=[self.session.id]))
        self.assertContains(d, "completed the test")

    def test_done_does_not_leak_score(self):
        d = self.client.get(reverse("exams:done", args=[self.session.id]))
        body = d.content.decode().lower()
        self.assertNotIn("score", body)
        self.assertNotIn("band", body)
