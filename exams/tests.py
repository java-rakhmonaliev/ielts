import json
import re
from io import StringIO

from unittest.mock import Mock, patch

from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from listening.models import ListeningTest
from reading.models import ReadingTest

from .models import (
    Enrollment,
    ExamSession,
    ListeningResult,
    MockExam,
    PracticeAttempt,
    PracticeDrill,
    ReadingResult,
    Sitting,
    SkillAttempt,
    SpeakingBooking,
    SpeakingSlot,
    Student,
    WritingPrompt,
    WritingResult,
)
from .services.scoring import score_answers, word_count
from .services.scoring import is_correct
from .services.bands import LISTENING, READING, overall_band, raw_to_band, writing_band
from .services.results_pdf import build_results_pdf
from .services.answer_sheet import build_answer_sheet
from .services.answer_sheet_pdf import build_answer_sheets_pdf
from decimal import Decimal

import fitz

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
    exam = MockExam.objects.create(
        title="Full Mock", published=True, listening_test=lt, reading_test=rt, writing_prompt=wp
    )
    # The supervised entry code lives on a Sitting now, not the mock.
    Sitting.objects.create(mock_exam=exam, name="Test sitting", code="EXAM2026")
    return exam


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

    def test_home_accepts_case_insensitive_code(self):
        r = self.client.post(reverse("exams:home"), {"exam_code": "exam2026"})
        self.assertRedirects(r, reverse("exams:start"))

    def test_home_accepts_a_mock_password_without_a_sitting(self):
        # A mock can be sat by its own password even with no Sitting set up.
        self.exam.password = "mock5"
        self.exam.save(update_fields=["password"])
        r = self.client.post(reverse("exams:home"), {"exam_code": "mock5"})
        self.assertRedirects(r, reverse("exams:start"))
        start = self.client.post(reverse("exams:start"), {"full_name": "Pw User", "consent": "on"})
        session = ExamSession.objects.get(student__full_name="Pw User")
        self.assertEqual(session.mock_exam, self.exam)
        self.assertIsNone(session.sitting)   # no Sitting — self-serve style

    def test_home_accepts_password_for_an_unpublished_mock(self):
        # A password-gated /exam mock need not be published to the dashboard.
        self.exam.password = "sundaymock"
        self.exam.published = False
        self.exam.save(update_fields=["password", "published"])
        r = self.client.post(reverse("exams:home"), {"exam_code": "sundaymock"})
        self.assertRedirects(r, reverse("exams:start"))

    def test_home_blank_password_never_matches(self):
        r = self.client.post(reverse("exams:home"), {"exam_code": ""})
        self.assertContains(r, "recognised")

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
        # Page data is delivered as a JSON block rather than inline JS, so check
        # the session actually arrives — not how it happens to be written.
        blob = re.search(
            r'<script id="wk-config" type="application/json">(.*?)</script>', body, re.S
        ).group(1)
        config = json.loads(blob)
        self.assertEqual(config["session"]["studentName"], "Ali")
        self.assertEqual(config["session"]["sessionId"], self.session.id)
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
        self.assertContains(w, 'onpaste="return false;"')
        self.assertContains(w, '["copy", "cut", "paste", "drop", "dragstart"]')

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


class BandConversionTests(TestCase):
    """The conversion tables are checked against a real reported cohort, so a
    change that silently shifts a boundary shows up here."""

    def test_listening_and_reading_use_their_own_tables(self):
        # 30 is band 7.0 in both, but 24 differs: 6.0 listening vs 6.0 reading,
        # while 19 is 5.5 reading and 5.5 listening — the tables diverge at 33.
        self.assertEqual(raw_to_band(33, LISTENING), 7.5)
        self.assertEqual(raw_to_band(33, READING), 7.5)
        self.assertEqual(raw_to_band(32, LISTENING), 7.5)
        self.assertEqual(raw_to_band(32, READING), 7.0)

    def test_scores_below_the_table_do_not_get_a_band(self):
        self.assertIsNone(raw_to_band(3, READING))
        self.assertIsNone(raw_to_band(2, LISTENING))
        self.assertIsNone(raw_to_band(None, LISTENING))

    def test_reported_cohort_converts_exactly(self):
        """Rows lifted from a real reported results sheet."""
        cases = [
            # (listening raw, band, reading raw, band)
            (36, 8.0, 24, 6.0),
            (34, 7.5, 26, 6.0),
            (28, 6.5, 21, 5.5),
            (22, 5.5, 9, 3.5),
            (10, 4.0, 30, 7.0),
        ]
        for l_raw, l_band, r_raw, r_band in cases:
            self.assertEqual(raw_to_band(l_raw, LISTENING), l_band)
            self.assertEqual(raw_to_band(r_raw, READING), r_band)

    def test_writing_band_weights_task_two_double(self):
        self.assertEqual(writing_band(7.0, 7.5), 7.5)   # 22/3 = 7.33 -> 7.5
        self.assertEqual(writing_band(3.0, 7.0), 5.5)   # 17/3 = 5.67 -> 5.5
        self.assertEqual(writing_band(5.0, 3.0), 3.5)   # 11/3 = 3.67 -> 3.5
        self.assertIsNone(writing_band(6.0, None))

    def test_overall_rounds_by_the_ielts_rule(self):
        # .125 rounds down, .875 rounds up, .625 lands on the half band.
        self.assertEqual(overall_band(8.0, 6.0, 7.5, 7.0), 7.0)
        self.assertEqual(overall_band(7.5, 6.0, 6.5, 7.5), 7.0)
        self.assertEqual(overall_band(8.0, 7.0, 5.0, 6.5), 6.5)

    def test_overall_requires_every_skill(self):
        self.assertIsNone(overall_band(8.0, 7.0, 6.0, None))
        self.assertIsNone(overall_band(8.0, 7.0, None, 6.0))


class ResultsPdfTests(TestCase):
    def setUp(self):
        listening = ListeningTest.objects.create(
            title="L", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        self.exam = MockExam.objects.create(
            title="Mock", password="code", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )

    def _session(self, name, l_raw, r_raw, speaking, t1, t2):
        student = Student.objects.create(full_name=name)
        session = ExamSession.objects.create(
            student=student, mock_exam=self.exam, speaking_band=speaking
        )
        ListeningResult.objects.create(session=session, score=l_raw, answers={})
        ReadingResult.objects.create(session=session, score=r_raw, answers={})
        WritingResult.objects.create(session=session, task1_band=t1, task2_band=t2)
        return session

    def test_session_exposes_derived_bands(self):
        session = self._session("A", 36, 30, Decimal("7.0"), Decimal("6.0"), Decimal("5.5"))
        self.assertEqual(session.listening_band, 8.0)
        self.assertEqual(session.reading_band, 7.0)
        self.assertEqual(session.writing_band, 5.5)
        self.assertEqual(session.overall_band, 7.0)

    def test_overall_is_absent_until_speaking_is_entered(self):
        session = self._session("B", 36, 30, None, Decimal("6.0"), Decimal("5.5"))
        self.assertIsNone(session.overall_band)

    def test_provisional_average_uses_only_the_marked_skills(self):
        # Listening 8.0, Reading 7.0 only — writing/speaking not in yet.
        student = Student.objects.create(full_name="Partial")
        s = ExamSession.objects.create(student=student, mock_exam=self.exam)
        ListeningResult.objects.create(session=s, score=36, answers={})
        ReadingResult.objects.create(session=s, score=30, answers={})
        self.assertIsNone(s.overall_band)          # incomplete -> no official overall
        self.assertAlmostEqual(s.provisional_average, 7.5)  # (8.0 + 7.0) / 2

    def test_provisional_average_is_none_when_nothing_is_marked(self):
        student = Student.objects.create(full_name="Unmarked")
        s = ExamSession.objects.create(student=student, mock_exam=self.exam)
        self.assertIsNone(s.provisional_average)

    def test_writing_band_override_wins_over_the_formula(self):
        session = self._session("Ovr", 36, 30, None, Decimal("5.0"), Decimal("6.0"))
        wr = WritingResult.objects.get(session=session)
        self.assertEqual(wr.auto_band, 5.5)   # (5.0 + 2*6.0) / 3
        self.assertEqual(wr.band, 5.5)        # no override yet -> formula
        wr.band_override = Decimal("6.5")
        wr.save()
        self.assertEqual(wr.auto_band, 5.5)   # formula still available for reference
        self.assertEqual(wr.band, 6.5)        # override wins
        # And it flows through to the session's writing band (reload: the session
        # cached its writing_result before the override was saved).
        session = ExamSession.objects.get(pk=session.pk)
        self.assertEqual(session.writing_band, 6.5)

    def test_pdf_renders_and_ranks_full_results_first(self):
        self._session("Top", 36, 31, Decimal("7.5"), Decimal("7.0"), Decimal("7.5"))
        self._session("Lower", 22, 19, Decimal("5.0"), Decimal("5.0"), Decimal("5.0"))
        self._session("NoSpeaking", 30, 30, None, Decimal("6.0"), Decimal("6.0"))

        pdf = build_results_pdf(ExamSession.objects.all())
        self.assertTrue(pdf.startswith(b"%PDF"))

        text = "".join(page.get_text() for page in fitz.open(stream=pdf, filetype="pdf"))
        self.assertIn("Top", text)
        self.assertIn("NoSpeaking", text)
        # Ranked section lists the stronger candidate above the weaker one.
        self.assertLess(text.index("Top"), text.index("Lower"))
        # Anyone without a speaking band is held out of the ranked table.
        self.assertIn("PARTIAL RESULTS", text)
        self.assertLess(text.index("PARTIAL RESULTS"), text.index("NoSpeaking"))


class TrueFalseNotGivenScoringTests(TestCase):
    """True/False/Not Given is modelled as a 3-option mcq, so the page submits
    the letter the candidate clicked while the answer key prints the word. They
    have to reduce to the same thing: when they didn't, every one of these
    questions was marked wrong however the candidate answered — silently, and
    for scores that had already been reported to students."""

    DATA = {
        "sections": [{
            "section_number": 1,
            "blocks": [{
                "type": "mcq",
                "questions": [
                    {"num": n, "text": f"q{n}", "options": ["True", "False", "Not Given"]}
                    for n in range(1, 5)
                ],
            }],
        }],
        "answer_key": {"1": "True", "2": "False", "3": "Not Given", "4": "False"},
    }

    def test_letters_are_marked_against_a_word_key(self):
        # a=True, b=False, c=Not Given. First three right, last one wrong.
        score, total = score_answers(self.DATA, {"1": "a", "2": "b", "3": "c", "4": "a"})
        self.assertEqual((score, total), (3, 4))

    def test_key_written_as_letters_still_works(self):
        """Some papers' keys do print the letter — both forms must mark."""
        data = json.loads(json.dumps(self.DATA))
        data["answer_key"] = {"1": "a", "2": "b", "3": "c", "4": "b"}
        score, _ = score_answers(data, {"1": "a", "2": "b", "3": "c", "4": "a"})
        self.assertEqual(score, 3)

    def test_case_and_spacing_in_the_key_do_not_matter(self):
        data = json.loads(json.dumps(self.DATA))
        data["answer_key"] = {"1": "TRUE", "2": "FALSE", "3": "NOT GIVEN", "4": "FALSE"}
        score, _ = score_answers(data, {"1": "a", "2": "b", "3": "c", "4": "b"})
        self.assertEqual(score, 4)

    def test_blank_answer_earns_nothing(self):
        score, _ = score_answers(self.DATA, {"1": "", "2": None, "3": "c", "4": "b"})
        self.assertEqual(score, 2)

    def test_answer_sheet_agrees_with_the_score(self):
        answers = {"1": "a", "2": "b", "3": "c", "4": "a"}
        rows = build_answer_sheet(self.DATA, answers)
        self.assertEqual(sum(r["awarded"] for r in rows), score_answers(self.DATA, answers)[0])
        by_num = {r["label"]: r for r in rows}
        # Both columns read the same way, so a correct row can't look wrong.
        self.assertEqual(by_num["1"]["given"], "A. True")
        self.assertEqual(by_num["1"]["correct"], "A. True")
        self.assertEqual(by_num["1"]["status"], "correct")

    def test_admin_flags_a_stored_score_that_no_longer_marks_the_same(self):
        """A stale total sitting above rows that all read 'correct' is exactly
        what looks like a second bug. The page has to say which number is
        which, rather than leaving it to be noticed."""
        listening = ListeningTest.objects.create(
            title="L", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data=self.DATA
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        exam = MockExam.objects.create(
            title="Mock", password="code", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        session = ExamSession.objects.create(
            student=Student.objects.create(full_name="Stale"), mock_exam=exam
        )
        result = ReadingResult.objects.create(
            session=session, score=0, answers={"1": "a", "2": "b", "3": "c", "4": "a"}
        )

        User = get_user_model()
        User.objects.create_superuser("admin2", "a@b.com", "pw123456")
        client = Client()
        client.login(username="admin2", password="pw123456")
        url = reverse("admin:exams_examsession_change", args=[session.pk])

        html = client.get(url).content.decode()
        self.assertIn("The stored score is 0 but these answers mark as 3", html)

        call_command("rescore_results", "--apply", stdout=StringIO())
        result.refresh_from_db()
        html = client.get(url).content.decode()
        self.assertNotIn("but these answers mark as", html)

    def test_rescore_command_repairs_scores_already_stored(self):
        """The fix has to reach results that were already submitted — those are
        the numbers students were given."""
        listening = ListeningTest.objects.create(
            title="L", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data=self.DATA
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        exam = MockExam.objects.create(
            title="Mock", password="code", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        session = ExamSession.objects.create(
            student=Student.objects.create(full_name="Marked Wrong"), mock_exam=exam
        )
        result = ReadingResult.objects.create(
            session=session, score=0,  # what the bug recorded
            answers={"1": "a", "2": "b", "3": "c", "4": "a"},
        )

        out = StringIO()
        call_command("rescore_results", stdout=out)
        self.assertIn("0 -> 3", out.getvalue())
        result.refresh_from_db()
        self.assertEqual(result.score, 0, "a dry run must not write")

        call_command("rescore_results", "--apply", stdout=StringIO())
        result.refresh_from_db()
        self.assertEqual(result.score, 3)


class AnswerRepresentationTests(TestCase):
    """Wherever a question is answered by picking rather than typing, the page
    submits one representation and the answer key may print the other: the page
    sends the letter clicked or the pool item dragged, while a real key prints
    "TRUE", the option's wording, or the option's letter. Scoring must accept
    either side in either form — when it didn't, whole question types were
    marked wrong for every candidate at once."""

    def _check(self, data, answers, expected):
        score, _ = score_answers(data, answers)
        self.assertEqual(score, expected)
        # The sheet shown to a student must never disagree with the mark.
        self.assertEqual(sum(r["awarded"] for r in build_answer_sheet(data, answers)), score)

    def test_mcq_key_written_as_the_option_text(self):
        data = {"sections": [{"blocks": [{"type": "mcq", "questions": [
            {"num": 1, "text": "", "options": ["food only", "a form of currency", "fuel"]}
        ]}]}], "answer_key": {"1": "a form of currency"}}
        self._check(data, {"1": "b"}, 1)

    def test_matching_key_left_as_letters(self):
        """Letters are rewritten to pool text when a test is extracted, but a
        paper saved before that, or edited by hand, still has raw letters."""
        data = {"sections": [{"blocks": [{"type": "matching",
            "pool": ["reception", "cafe", "library"],
            "slots": [{"num": 1}, {"num": 2}]}]}],
            "answer_key": {"1": "A", "2": "B"}}
        self._check(data, {"1": "reception", "2": "cafe"}, 2)

    def test_word_bank_key_left_as_letters(self):
        data = {"sections": [{"blocks": [{"type": "note",
            "rows": ["x {{1}} y {{2}}"], "pool": ["funding", "skills"]}]}],
            "answer_key": {"1": "B", "2": "A"}}
        self._check(data, {"1": "skills", "2": "funding"}, 2)

    def test_paragraph_matching_pool_of_real_letters_still_works(self):
        """Here the options genuinely are "A"/"B"/"C", so a letter must not be
        re-read as an index into itself and shifted."""
        data = {"sections": [{"blocks": [{"type": "matching",
            "pool": ["A", "B", "C"], "slots": [{"num": 1}, {"num": 2}]}]}],
            "answer_key": {"1": "C", "2": "A"}}
        self._check(data, {"1": "C", "2": "A"}, 2)
        self._check(data, {"1": "A", "2": "A"}, 1)

    def test_choose_two_key_written_as_option_text(self):
        data = {"sections": [{"blocks": [{"type": "multi_mcq", "text": "",
            "options": ["pool", "track", "studio", "court"], "nums": [1, 2]}]}],
            "answer_key": {"1": "track", "2": "court"}}
        self._check(data, {"1": "d", "2": "b"}, 2)   # picked in the other order

    def test_typed_answers_keep_their_accepted_alternatives(self):
        data = {"sections": [{"blocks": [{"type": "note", "rows": ["x {{1}}"]}]}],
                "answer_key": {"1": "September/Sept"}}
        self._check(data, {"1": "sept"}, 1)

    def test_a_wrong_choice_is_still_wrong(self):
        data = {"sections": [{"blocks": [{"type": "mcq", "questions": [
            {"num": 1, "text": "", "options": ["True", "False", "Not Given"]}
        ]}]}], "answer_key": {"1": "False"}}
        self._check(data, {"1": "a"}, 0)


class AnswerSheetTests(TestCase):
    """The per-question record shown to a student who disputes a mark."""

    DATA = {
        "parts": [{
            "part_number": 1,
            "blocks": [
                {"type": "note", "rows": ["Starts in {{1}}", "Cost $ {{2}}"]},
                {"type": "multi_mcq", "text": "Which TWO are new?",
                 "options": ["pool", "track", "studio", "court"], "nums": [3, 4]},
                {"type": "mcq", "questions": [
                    {"num": 5, "text": "Deposit due", "options": ["today", "next week", "on arrival"]}
                ]},
            ],
        }],
        "answer_key": {"1": "September/Sept", "2": "75", "3": "b", "4": "d", "5": "c"},
    }

    def _sheet(self, answers):
        return {row["label"]: row for row in build_answer_sheet(self.DATA, answers)}

    def test_marks_add_up_to_the_score_that_was_awarded(self):
        """The sheet is the justification for the score, so a row that says
        'wrong' next to a mark the student was given would be indefensible."""
        answers = {"1": "Sept", "2": "57", "3": "d", "4": "a", "5": "c"}
        rows = build_answer_sheet(self.DATA, answers)
        awarded = sum(row["awarded"] for row in rows)
        score, _ = score_answers(self.DATA, answers)
        self.assertEqual(awarded, score)

    def test_choose_two_is_one_row_marked_as_a_set(self):
        """Split across two rows it looks like the candidate was penalised for
        the order they ticked the boxes in, which is not how it is marked."""
        sheet = self._sheet({"3": "d", "4": "b"})
        self.assertNotIn("3", sheet)
        row = sheet["3–4"]
        self.assertEqual(row["awarded"], 2)
        self.assertEqual(row["status"], "correct")

    def test_choose_two_half_right_is_shown_as_partial(self):
        row = self._sheet({"3": "d", "4": "a"})["3–4"]
        self.assertEqual((row["awarded"], row["possible"]), (1, 2))
        self.assertEqual(row["status"], "partial")

    def test_multiple_choice_shows_the_option_not_just_the_letter(self):
        row = self._sheet({"5": "c"})["5"]
        self.assertEqual(row["given"], "C. on arrival")
        self.assertEqual(row["correct"], "C. on arrival")

    def test_accepted_alternatives_are_all_shown(self):
        row = self._sheet({"1": "Sept"})["1"]
        self.assertEqual(row["status"], "correct")
        self.assertIn("September", row["correct"])
        self.assertIn("Sept", row["correct"])

    def test_unanswered_is_distinguished_from_wrong(self):
        sheet = self._sheet({"1": "", "2": "57"})
        self.assertEqual(sheet["1"]["status"], "blank")
        self.assertEqual(sheet["2"]["status"], "wrong")

    def test_pdf_renders_every_answer(self):
        listening = ListeningTest.objects.create(
            title="L", password="p", raw_pdf="x.pdf", extracted_data=self.DATA
        )
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        exam = MockExam.objects.create(
            title="Mock", password="code", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        student = Student.objects.create(full_name="Disputing Student")
        session = ExamSession.objects.create(student=student, mock_exam=exam)
        ListeningResult.objects.create(
            session=session, score=3,
            answers={"1": "Sept", "2": "57", "3": "d", "4": "a", "5": "c"},
        )
        WritingResult.objects.create(
            session=session,
            task1_text="The chart shows a clear upward trend over the decade.",
            task2_text="In my opinion, the benefits outweigh the drawbacks.",
            task1_word_count=10, task2_word_count=9,
            task1_band=Decimal("6.0"), task2_band=Decimal("6.5"),
        )

        pdf = build_answer_sheets_pdf(ExamSession.objects.filter(pk=session.pk))
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = "".join(page.get_text() for page in fitz.open(stream=pdf, filetype="pdf"))
        self.assertIn("Disputing Student", text)
        self.assertIn("57", text)          # what they put
        self.assertIn("75", text)          # what the key says
        self.assertIn("3–4", text)         # the choose-TWO group, not 3 and 4 apart
        self.assertIn("C. on arrival", text)
        # Writing is now on the sheet: both tasks, their prompts and the text.
        self.assertIn("WRITING", text)
        self.assertIn("clear upward trend", text)      # their Task 1 words
        self.assertIn("benefits outweigh", text)       # their Task 2 words
        self.assertIn("q1", text)                      # the Task 1 prompt

    def test_pdf_shows_writing_even_with_no_listening_or_reading(self):
        """A student who only has Writing marked still gets a sheet with it, not
        the 'nothing on record' fallback."""
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(
            title="W", task1_question="Describe the graph", task2_question="Discuss both views"
        )
        exam = MockExam.objects.create(
            title="Mock", password="code2", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        # No ListeningResult / ReadingResult — only the Writing is on record.
        session = ExamSession.objects.create(
            student=Student.objects.create(full_name="Writer Only"), mock_exam=exam,
        )
        WritingResult.objects.create(
            session=session, task1_text="A short response.", task2_text="",
            task1_word_count=3, task2_word_count=0, task1_band=Decimal("5.5"),
        )
        pdf = build_answer_sheets_pdf(ExamSession.objects.filter(pk=session.pk))
        text = "".join(page.get_text() for page in fitz.open(stream=pdf, filetype="pdf"))
        self.assertIn("Writer Only", text)
        self.assertIn("WRITING", text)
        self.assertIn("A short response.", text)
        self.assertIn("no response submitted", text)   # empty Task 2
        self.assertNotIn("no Writing", text)           # not the empty-sheet fallback


class AdminUiTests(TestCase):
    def setUp(self):
        self.client = Client()
        User = get_user_model()
        User.objects.create_superuser("boss", "b@example.com", "pw-12345-xyz")
        self.client.force_login(User.objects.get(username="boss"))
        # The action bar only renders when the changelist has rows.
        ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")

    def test_test_changelist_loads_without_manual_extract_actions(self):
        """Extraction/generation is automatic on upload now, so the bulk
        'Extract & Generate' actions are gone — the changelist still loads."""
        r = self.client.get("/admin/listening/listeningtest/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('data-wk-action="action_process"', r.content.decode())

    @override_settings(AI_PROVIDER="claude", ANTHROPIC_API_KEY="x", AUTO_EXTRACT_ON_UPLOAD=True)
    def test_uploading_a_pdf_auto_extracts(self):
        """Saving a test with a new PDF kicks off extraction+generation itself."""
        from django.contrib.admin.sites import site
        from reading.admin import ReadingTestAdmin
        ma = ReadingTestAdmin(ReadingTest, site)
        obj = ReadingTest(title="Auto", slug="auto", password="p", raw_pdf="x.pdf")
        form = Mock(changed_data=["raw_pdf"])
        with patch.object(ReadingTestAdmin, "_process") as mock_proc:
            ma.save_model(Mock(), obj, form, change=False)
        self.assertTrue(mock_proc.called)

    @override_settings(AI_PROVIDER="claude", ANTHROPIC_API_KEY="", AUTO_EXTRACT_ON_UPLOAD=True)
    def test_no_ai_key_means_no_auto_extract(self):
        from django.contrib.admin.sites import site
        from reading.admin import ReadingTestAdmin
        ma = ReadingTestAdmin(ReadingTest, site)
        obj = ReadingTest(title="Manual", slug="manual", password="p", raw_pdf="x.pdf")
        form = Mock(changed_data=["raw_pdf"])
        with patch.object(ReadingTestAdmin, "_process") as mock_proc:
            ma.save_model(Mock(), obj, form, change=False)
        self.assertFalse(mock_proc.called)

    def test_auto_written_records_stay_off_the_dashboard(self):
        r = self.client.get("/admin/", HTTP_HOST="localhost")
        body = r.content.decode()
        for hidden in ("/admin/exams/listeningresult/",
                       "/admin/exams/readingresult/", "/admin/exams/practiceattempt/",
                       "/admin/auth/group/"):
            self.assertNotIn(hidden, body)
        # The things you actually act on are still there — including Students
        # (now the registrations/approval queue) and Enrollments.
        self.assertIn("/admin/exams/mockexam/", body)
        self.assertIn("/admin/exams/examsession/", body)
        self.assertIn("/admin/exams/student/", body)
        # Enrollment has no admin page anymore (Pro is the access model).
        self.assertNotIn("/admin/exams/enrollment/", body)

    def test_hidden_records_are_still_reachable_directly(self):
        """Hidden from the index, not removed — links and inlines still work."""
        r = self.client.get("/admin/exams/student/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)

    def test_brand_mark_and_favicon_are_served(self):
        r = self.client.get("/admin/", HTTP_HOST="localhost")
        body = r.content.decode()
        self.assertIn("wk-logo", body)
        self.assertIn("favicon.png", body)

    def test_exam_sessions_open_as_a_folder_per_sitting(self):
        """No sitting selected -> a folder per supervised sitting (with a student
        count). Opening one -> the filtered table plus a way back."""
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        mock = MockExam.objects.create(
            title="Cambridge 21", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        march = Sitting.objects.create(mock_exam=mock, name="March class", code="MAR")
        april = Sitting.objects.create(mock_exam=mock, name="April class", code="APR")
        s1 = Student.objects.create(full_name="Aisha")
        s2 = Student.objects.create(full_name="Bek")
        ExamSession.objects.create(student=s1, mock_exam=mock, sitting=march)
        ExamSession.objects.create(student=s2, mock_exam=mock, sitting=march)
        ExamSession.objects.create(student=s1, mock_exam=mock, sitting=april)

        landing = self.client.get("/admin/exams/examsession/", HTTP_HOST="localhost")
        body = landing.content.decode()
        self.assertIn("wk-folder", body)
        self.assertIn("March class", body)
        self.assertIn("April class", body)
        self.assertIn("2 students", body)   # March
        self.assertIn("1 student", body)    # April (singular)
        self.assertNotIn("Aisha", body)     # folders only, no rows

        opened = self.client.get(
            f"/admin/exams/examsession/?sitting__id__exact={march.pk}",
            HTTP_HOST="localhost",
        )
        obody = opened.content.decode()
        self.assertIn("Aisha", obody)
        self.assertIn("Bek", obody)
        self.assertNotIn("wk-folder", obody)
        self.assertIn("All sittings", obody)

    def test_self_serve_sessions_group_into_a_folder_per_mock(self):
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        full = MockExam.objects.create(
            title="Alpha Full", listening_test=listening, reading_test=reading, writing_prompt=prompt,
        )
        mini = MockExam.objects.create(
            title="Beta Mini", listening_test=listening, reading_test=reading,  # no writing -> mini
        )
        # Self-serve attempts (no sitting) across two different mocks.
        ExamSession.objects.create(student=Student.objects.create(full_name="A"), mock_exam=full)
        ExamSession.objects.create(student=Student.objects.create(full_name="B"), mock_exam=full)
        ExamSession.objects.create(student=Student.objects.create(full_name="C"), mock_exam=mini)

        body = self.client.get("/admin/exams/examsession/", HTTP_HOST="localhost").content.decode()
        # A folder per mock, not one lump — each labelled by its format.
        self.assertIn("Alpha Full", body)
        self.assertIn("Beta Mini", body)
        self.assertIn("self-serve", body)
        self.assertNotIn("Platform (self-serve)", body)   # the old single lump is gone
        # Opening one mock's folder ranks only that mock's students.
        opened = self.client.get(
            f"/admin/exams/examsession/?sitting__isnull=1&mock_exam__id__exact={mini.pk}",
            HTTP_HOST="localhost",
        ).content.decode()
        self.assertIn("C", opened)
        self.assertNotIn("wk-folder", opened)

    def test_open_folder_ranks_students_and_shows_a_distribution(self):
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        mock = MockExam.objects.create(
            title="Ranked Mock", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        self.sitting = Sitting.objects.create(mock_exam=mock, name="Class", code="RANK")

        def sit(name, l_raw, r_raw, speaking=None, t1=None, t2=None):
            s = ExamSession.objects.create(
                student=Student.objects.create(full_name=name),
                mock_exam=mock, sitting=self.sitting, speaking_band=speaking,
            )
            ListeningResult.objects.create(session=s, score=l_raw, answers={})
            ReadingResult.objects.create(session=s, score=r_raw, answers={})
            if t1 is not None:
                WritingResult.objects.create(session=s, task1_band=t1, task2_band=t2)
            return s

        sit("Top", 39, 39, Decimal("8.0"), Decimal("8.0"), Decimal("8.0"))   # avg 8.5
        sit("Mid", 30, 30)                                                    # avg 7.0 (partial)
        sit("Low", 16, 15, Decimal("5.0"))                                    # avg 5.0 (partial)

        r = self.client.get(
            f"/admin/exams/examsession/?sitting__id__exact={self.sitting.pk}",
            HTTP_HOST="localhost",
        )
        body = r.content.decode()
        # The diagram and ranking both render.
        self.assertIn("Band distribution", body)
        self.assertIn("Ranking", body)
        self.assertIn("wk-bar", body)
        # Best average first, even though Mid and Low have no writing yet.
        self.assertLess(body.index("Top"), body.index("Mid"))
        self.assertLess(body.index("Mid"), body.index("Low"))


class PracticeDrillFlowTests(TestCase):
    """A practice drill: name/password gate -> sit the (optionally partial) test
    -> scored on the spot -> a PracticeAttempt is logged and results shown."""

    # A listening test with two parts, so a Part-2-only drill really is a subset.
    TWO_PART = {
        "parts": [
            {"part_number": 1, "instructions": "L.", "blocks": [
                {"type": "note", "title": "", "rows": ["A {{1}}", "B {{2}}"]},
            ]},
            {"part_number": 2, "instructions": "L.", "blocks": [
                {"type": "note", "title": "", "rows": ["C {{3}}", "D {{4}}"]},
                {"type": "mcq", "instructions": "Choose", "questions": [
                    {"num": 5, "text": "q", "options": ["x", "y"]}]},
            ]},
        ],
        "answer_key": {"1": "one", "2": "two", "3": "three", "4": "four", "5": "a"},
    }

    def setUp(self):
        self.client = Client()
        self.test = ListeningTest.objects.create(
            title="Cam 21 | Listening 1", password="p", extracted_data=self.TWO_PART,
        )
        self.drill = PracticeDrill.objects.create(
            title="cam 21", skill=PracticeDrill.Skill.LISTENING,
            listening_test=self.test, include_parts=[2],
        )

    def _unlock(self, name="Aziz", password=""):
        return self.client.post(
            reverse("exams:practice", args=[self.drill.slug]),
            {"full_name": name, "password": password}, HTTP_HOST="localhost",
        )

    def test_landing_shows_the_drill_and_its_scope(self):
        r = self.client.get(reverse("exams:practice", args=[self.drill.slug]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("cam 21", body)
        self.assertIn("Listening · Part 2", body)  # scope label

    def test_inactive_drill_is_404(self):
        self.drill.is_active = False
        self.drill.save()
        r = self.client.get(reverse("exams:practice", args=[self.drill.slug]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 404)

    def test_name_is_required_to_start(self):
        r = self._unlock(name="")
        self.assertEqual(r.status_code, 200)  # re-renders with an error, no redirect
        self.assertIn("enter your name", r.content.decode())

    def test_take_requires_unlocking_first(self):
        r = self.client.get(reverse("exams:practice_take", args=[self.drill.slug]), HTTP_HOST="localhost")
        self.assertRedirects(
            r, reverse("exams:practice", args=[self.drill.slug]), fetch_redirect_response=False
        )

    def test_take_serves_only_the_selected_part(self):
        self._unlock()
        r = self.client.get(reverse("exams:practice_take", args=[self.drill.slug]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        # Part 2's questions are embedded; Part 1's are not, and the key is
        # stripped (its answer values must not reach the page before submitting).
        self.assertIn('"3"', body)
        self.assertNotIn('"one"', body)      # a Part 1 answer, only ever in the key
        self.assertNotIn('"four"', body)     # a Part 2 answer, stripped with the key

    def test_submit_scores_the_subset_and_logs_an_attempt(self):
        self._unlock(name="Dilnoza")
        # 3 and 5 right, 4 wrong, blank — out of the four Part-2 questions (3,4,5).
        payload = {"answers": {"3": "three", "4": "nope", "5": "a"}, "tab_switches": 1}
        r = self.client.post(
            reverse("exams:practice_submit", args=[self.drill.slug]),
            data=json.dumps(payload), content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn("results", r.json()["next"])
        attempt = PracticeAttempt.objects.get()
        self.assertEqual(attempt.student_name, "Dilnoza")
        self.assertEqual((attempt.score, attempt.total), (2, 3))   # 3 of 3 Part-2 Qs, 2 correct
        self.assertEqual(attempt.tab_switches, 1)

    def test_submit_requires_unlocking(self):
        r = self.client.post(
            reverse("exams:practice_submit", args=[self.drill.slug]),
            data=json.dumps({"answers": {}}), content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(r.status_code, 404)

    def test_results_show_score_and_every_answer(self):
        self._unlock()
        self.client.post(
            reverse("exams:practice_submit", args=[self.drill.slug]),
            data=json.dumps({"answers": {"3": "three", "4": "nope", "5": "a"}}),
            content_type="application/json", HTTP_HOST="localhost",
        )
        r = self.client.get(reverse("exams:practice_results", args=[self.drill.slug]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("2", body)          # score
        self.assertIn("three", body)      # a right answer
        self.assertIn("four", body)       # the correct answer they missed
        # Only the three Part-2 questions are reviewed, not Part 1.
        self.assertIn(">3<", body)
        self.assertNotIn(">1<", body)

    def test_admin_offers_a_copy_link_for_the_drill(self):
        User = get_user_model()
        User.objects.create_superuser("boss2", "b2@example.com", "pw-12345-xyz")
        self.client.force_login(User.objects.get(username="boss2"))
        path = reverse("exams:practice", args=[self.drill.slug])
        # Compact Copy button on the changelist.
        cl = self.client.get("/admin/exams/practicedrill/", HTTP_HOST="localhost")
        self.assertContains(cl, path)
        # The link field + Copy link button on the drill's own page.
        ch = self.client.get(
            f"/admin/exams/practicedrill/{self.drill.pk}/change/", HTTP_HOST="localhost"
        )
        self.assertContains(ch, path)
        self.assertContains(ch, "Copy link")

    def test_parts_form_saves_ticked_numbers_as_ints(self):
        from .admin import PracticeDrillForm
        form = PracticeDrillForm(data={
            "title": "d2", "slug": "d2", "password": "", "skill": "listening",
            "listening_test": self.test.pk, "include_parts": ["1", "3"], "is_active": "on",
        })
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save()
        self.assertEqual(obj.include_parts, [1, 3])

    def test_parts_form_preloads_existing_selection(self):
        from .admin import PracticeDrillForm
        form = PracticeDrillForm(instance=self.drill)  # include_parts=[2]
        self.assertEqual(form.initial["include_parts"], ["2"])

    def test_admin_form_uses_part_buttons_not_raw_json(self):
        User = get_user_model()
        User.objects.create_superuser("boss3", "b3@example.com", "pw-12345-xyz")
        self.client.force_login(User.objects.get(username="boss3"))
        r = self.client.get(
            f"/admin/exams/practicedrill/{self.drill.pk}/change/", HTTP_HOST="localhost"
        )
        body = r.content.decode()
        self.assertContains(r, "practice_drill.js")      # the skill-aware script
        self.assertIn('id="id_include_parts"', body)      # checkbox group, not a textarea
        self.assertIn('name="include_parts" value="2"', body)  # part 2 ticked

    def test_reading_drill_full_test_runs(self):
        rt = ReadingTest.objects.create(title="R", password="p", extracted_data=R_DATA)
        drill = PracticeDrill.objects.create(
            title="reading drill", skill=PracticeDrill.Skill.READING,
            reading_test=rt, include_parts=[],
        )
        self.client.post(
            reverse("exams:practice", args=[drill.slug]),
            {"full_name": "Bek"}, HTTP_HOST="localhost",
        )
        take = self.client.get(reverse("exams:practice_take", args=[drill.slug]), HTTP_HOST="localhost")
        self.assertEqual(take.status_code, 200)
        self.client.post(
            reverse("exams:practice_submit", args=[drill.slug]),
            data=json.dumps({"answers": {"1": "sun", "2": "moon"}}),
            content_type="application/json", HTTP_HOST="localhost",
        )
        attempt = PracticeAttempt.objects.get(drill=drill)
        self.assertEqual((attempt.score, attempt.total), (2, 2))


class PortalAccountTests(TestCase):
    """Registered students: register -> pending -> approve -> log in -> sit an
    enrolled mock -> results only once published."""

    def setUp(self):
        self.client = Client()
        self.exam = _make_exam()

    def _bot_verify(self, token, tg_id=555001, phone="+998900000000", name="Ann Lee"):
        """Simulate the bot side of verification: /start <token>, then a shared
        contact. Network calls (send_message) are mocked out."""
        from exams.services import telegram as tg
        with patch.object(tg, "send_message"):
            tg.process_update({"message": {
                "from": {"id": tg_id, "first_name": name}, "chat": {"id": tg_id},
                "text": f"/start {token}"}})
            tg.process_update({"message": {
                "from": {"id": tg_id, "first_name": name}, "chat": {"id": tg_id},
                "contact": {"user_id": tg_id, "phone_number": phone, "first_name": name}}})

    def test_landing_is_public_and_points_to_signup(self):
        r = self.client.get(reverse("exams:landing"), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "free mock")
        self.assertContains(r, reverse("exams:register"))
        self.assertContains(r, reverse("exams:login"))

    def test_landing_sends_logged_in_students_to_their_hub(self):
        self._approved_student(email="z@example.com", name="Z")
        r = self.client.get(reverse("exams:landing"), HTTP_HOST="localhost")
        self.assertRedirects(r, reverse("exams:dashboard"), fetch_redirect_response=False)

    @override_settings(TELEGRAM_BOT_USERNAME="testbot")
    def test_telegram_verification_creates_and_logs_in(self):
        r = self.client.post(reverse("exams:tg_begin"), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        token = self.client.session["tg_auth_token"]
        # Not verified yet.
        self.assertEqual(
            self.client.get(reverse("exams:tg_poll"), HTTP_HOST="localhost").json()["status"],
            "waiting",
        )
        # Bot completes verification.
        self._bot_verify(token, tg_id=555001, name="Ann Lee")
        out = self.client.get(reverse("exams:tg_poll"), HTTP_HOST="localhost").json()
        self.assertEqual(out["status"], "ok")
        self.assertIn("_auth_user_id", self.client.session)   # logged in, no password
        student = Student.objects.get(telegram_id=555001)
        self.assertEqual(student.full_name, "Ann Lee")
        self.assertEqual(student.contact, "+998900000000")
        self.assertTrue(student.user.is_active)               # verification == approval

    @override_settings(TELEGRAM_BOT_USERNAME="testbot")
    def test_returning_telegram_user_reuses_the_same_account(self):
        self.client.post(reverse("exams:tg_begin"), HTTP_HOST="localhost")
        self._bot_verify(self.client.session["tg_auth_token"], tg_id=555002, name="Bek")
        self.client.get(reverse("exams:tg_poll"), HTTP_HOST="localhost")
        self.client.post(reverse("exams:logout"), HTTP_HOST="localhost")
        # Comes back later, same Telegram id.
        self.client.post(reverse("exams:tg_begin"), HTTP_HOST="localhost")
        self._bot_verify(self.client.session["tg_auth_token"], tg_id=555002, name="Bek")
        self.client.get(reverse("exams:tg_poll"), HTTP_HOST="localhost")
        self.assertEqual(Student.objects.filter(telegram_id=555002).count(), 1)

    def test_webhook_rejects_a_bad_secret(self):
        r = self.client.post(
            reverse("exams:telegram_webhook", args=["wrong"]),
            data="{}", content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(r.status_code, 403)

    @override_settings(TELEGRAM_WEBHOOK_SECRET="s3cret")
    def test_webhook_accepts_a_good_secret(self):
        payload = {"message": {"from": {"id": 777, "first_name": "Cy"},
                               "chat": {"id": 777}, "text": "/start nope"}}
        with patch("exams.services.telegram.send_message"):
            r = self.client.post(
                reverse("exams:telegram_webhook", args=["s3cret"]),
                data=json.dumps(payload), content_type="application/json", HTTP_HOST="localhost",
            )
        self.assertEqual(r.status_code, 200)

    def _approved_student(self, email="bob@example.com", name="Bob"):
        User = get_user_model()
        user = User.objects.create_user(username=email, email=email, password="pw-123456", is_active=True)
        student = Student.objects.create(user=user, full_name=name)
        self.client.force_login(user)
        return student

    def test_enrolled_mock_shows_ready_to_sit_and_starts(self):
        student = self._approved_student()
        Enrollment.objects.create(student=student, mock_exam=self.exam)
        dash = self.client.get(reverse("exams:dashboard"), HTTP_HOST="localhost")
        self.assertContains(dash, "Ready to sit")
        self.assertContains(dash, self.exam.title)

        r = self.client.post(reverse("exams:start_mock", args=[self.exam.id]), HTTP_HOST="localhost")
        session = ExamSession.objects.get(student=student, mock_exam=self.exam)
        self.assertRedirects(
            r, reverse("exams:listening", args=[session.id]), fetch_redirect_response=False
        )

    def test_results_hidden_until_published(self):
        student = self._approved_student()
        session = ExamSession.objects.create(
            student=student, mock_exam=self.exam,
            status=ExamSession.Status.COMPLETED, speaking_band=Decimal("7.0"),
        )
        ListeningResult.objects.create(session=session, score=30, answers={})
        ReadingResult.objects.create(session=session, score=30, answers={})
        WritingResult.objects.create(session=session, task1_band=Decimal("6.0"), task2_band=Decimal("6.0"))

        pending = self.client.get(reverse("exams:result", args=[session.id]), HTTP_HOST="localhost")
        self.assertContains(pending, "aren't ready")
        self.assertNotContains(pending, "Overall Band Score")

        session.results_published = True
        session.save(update_fields=["results_published"])
        shown = self.client.get(reverse("exams:result", args=[session.id]), HTTP_HOST="localhost")
        self.assertContains(shown, "Overall Band Score")
        self.assertContains(shown, "Test Report Form")

    def _mini_mock(self):
        lt = ListeningTest.objects.create(title="ML", password="ml", extracted_data=L_DATA)
        rt = ReadingTest.objects.create(title="MR", password="mr", extracted_data=R_DATA)
        return MockExam.objects.create(
            title="Mini Mock", published=True, listening_test=lt, reading_test=rt,
        )   # no writing_prompt -> mini

    def _submit(self, part, session, answers):
        return self.client.post(
            reverse("exams:submit", args=[part]),
            data=json.dumps({"session_id": session.id, "answers": answers}),
            content_type="application/json", HTTP_HOST="localhost",
        )

    def test_mini_mock_is_listening_plus_reading_with_instant_result(self):
        student = self._approved_student(email="mini@example.com", name="Mina")
        mock = self._mini_mock()
        dash = self.client.get(reverse("exams:dashboard"), HTTP_HOST="localhost")
        self.assertContains(dash, "Mini mock")            # labelled on the dashboard

        self.client.post(reverse("exams:start_mock", args=[mock.id]), HTTP_HOST="localhost")
        session = ExamSession.objects.get(student=student, mock_exam=mock)

        # Listening advances to Reading as usual.
        r = self._submit("listening", session, {"1": "sun", "2": "moon"})
        self.assertEqual(r.json()["next"], reverse("exams:reading", args=[session.id]))

        # Reading is the LAST stage of a mini mock — it finishes to 'done', not writing.
        r = self._submit("reading", session, {"1": "a", "2": "b"})
        self.assertEqual(r.json()["next"], reverse("exams:done", args=[session.id]))
        session.refresh_from_db()
        self.assertEqual(session.status, ExamSession.Status.COMPLETED)
        self.assertTrue(session.results_published)        # self-serve publishes at once

        # 'done' drops the student straight onto their result page.
        done = self.client.get(reverse("exams:done", args=[session.id]), HTTP_HOST="localhost")
        self.assertRedirects(done, reverse("exams:result", args=[session.id]),
                             fetch_redirect_response=False)

        page = self.client.get(reverse("exams:result", args=[session.id]), HTTP_HOST="localhost")
        self.assertContains(page, "Overall Band Score")
        self.assertContains(page, 'data-skill="listening"')
        self.assertContains(page, 'data-skill="reading"')
        self.assertNotContains(page, 'data-skill="writing"')   # no Writing in a mini mock

    @override_settings(TELEGRAM_BOT_TOKEN="x", SITE_URL="https://wunderkindlc.uz")
    def test_publishing_notifies_the_student_on_telegram(self):
        from exams.services import telegram as tg
        User = get_user_model()
        u = User.objects.create_user(username="tg55", is_active=True)
        u.set_unusable_password(); u.save()
        student = Student.objects.create(user=u, full_name="Tg", telegram_id=55555)
        session = ExamSession.objects.create(
            student=student, mock_exam=self.exam, status=ExamSession.Status.COMPLETED)
        boss = User.objects.create_superuser("boss7", "b7@example.com", "pw-12345-xyz")
        admin = Client(); admin.force_login(boss)
        with patch.object(tg, "notify_async") as mock_notify:
            admin.post("/admin/exams/examsession/", {
                "action": "publish_results", "_selected_action": [str(session.pk)],
            }, HTTP_HOST="localhost")
        session.refresh_from_db()
        self.assertTrue(session.results_published)
        self.assertTrue(mock_notify.called)
        items = mock_notify.call_args[0][0]
        self.assertEqual(items[0][0], 55555)               # chat id = telegram_id
        self.assertIn("ready", items[0][1].lower())
        self.assertIn(f"/my/result/{session.id}/", items[0][1])

    def test_cannot_view_another_students_result(self):
        mine = self._approved_student(email="me@example.com", name="Me")
        other_user = get_user_model().objects.create_user(
            username="x@example.com", email="x@example.com", password="pw-123456", is_active=True)
        other = Student.objects.create(user=other_user, full_name="Other")
        their_session = ExamSession.objects.create(
            student=other, mock_exam=self.exam, results_published=True,
        )
        r = self.client.get(reverse("exams:result", args=[their_session.id]), HTTP_HOST="localhost")
        self.assertRedirects(r, reverse("exams:dashboard"), fetch_redirect_response=False)

    def test_profile_edit_and_password_change(self):
        student = self._approved_student(email="p@example.com", name="Old Name")
        r = self.client.post(reverse("exams:profile"), {
            "action": "details", "full_name": "New Name", "contact": "@newtg",
        }, HTTP_HOST="localhost")
        self.assertContains(r, "Profile saved")
        student.refresh_from_db()
        self.assertEqual(student.full_name, "New Name")
        self.assertEqual(student.contact, "@newtg")

        r = self.client.post(reverse("exams:profile"), {
            "action": "password", "current_password": "pw-123456", "new_password": "newpass123",
        }, HTTP_HOST="localhost")
        self.assertContains(r, "Password changed")
        self.assertIn("_auth_user_id", self.client.session)   # still logged in
        student.user.refresh_from_db()
        self.assertTrue(student.user.check_password("newpass123"))

    def test_profile_rejects_wrong_current_password(self):
        self._approved_student(email="q@example.com")
        r = self.client.post(reverse("exams:profile"), {
            "action": "password", "current_password": "WRONG", "new_password": "newpass123",
        }, HTTP_HOST="localhost")
        self.assertContains(r, "current password is incorrect")

    def test_admin_approve_action_activates_the_account(self):
        User = get_user_model()
        # A manually-created pending account (the admin/Telegram-manual path).
        pending = User.objects.create_user(
            username="cara@example.com", email="cara@example.com",
            password="pw-123456", is_active=False,
        )
        student = Student.objects.create(user=pending, full_name="Cara")
        User.objects.create_superuser("boss4", "b4@example.com", "pw-12345-xyz")
        self.client.force_login(User.objects.get(username="boss4"))
        self.client.post("/admin/exams/student/", {
            "action": "approve_accounts",
            "_selected_action": [str(student.pk)],
        }, HTTP_HOST="localhost")
        student.user.refresh_from_db()
        self.assertTrue(student.user.is_active)


class FreemiumTests(TestCase):
    """Free tier: the first mock is free; the rest are locked until Pro (or an
    explicit enrollment)."""

    def setUp(self):
        self.client = Client()
        self.m1 = self._mock("Mock Alpha")
        self.m2 = self._mock("Mock Beta")

    def _mock(self, title):
        lt = ListeningTest.objects.create(title="L", password="p", extracted_data=L_DATA)
        rt = ReadingTest.objects.create(title="R", password="p", extracted_data=R_DATA)
        wp = WritingPrompt.objects.create(title="W", task1_question="q", task2_question="q")
        return MockExam.objects.create(
            title=title, published=True, listening_test=lt, reading_test=rt, writing_prompt=wp,
        )

    def _student(self, name="Stu", pro=False, tg=900001):
        User = get_user_model()
        user = User.objects.create_user(username=f"tg{tg}", is_active=True)
        user.set_unusable_password()
        user.save()
        student = Student.objects.create(user=user, full_name=name, telegram_id=tg, is_pro=pro)
        self.client.force_login(user)
        return student

    def test_before_first_start_all_mocks_are_free(self):
        self._student()
        r = self.client.get(reverse("exams:dashboard"), HTTP_HOST="localhost")
        self.assertContains(r, "first full mock is free")
        self.assertContains(r, "Mock Alpha")
        self.assertContains(r, "Mock Beta")
        self.assertNotContains(r, "Unlock with Pro")

    def test_second_mock_locks_after_the_first_is_started(self):
        self._student()
        self.client.post(reverse("exams:start_mock", args=[self.m1.id]), HTTP_HOST="localhost")
        r = self.client.get(reverse("exams:dashboard"), HTTP_HOST="localhost")
        self.assertContains(r, "More mocks")   # locked -> buy per mock

    def test_free_student_cannot_start_a_second_mock(self):
        student = self._student()
        self.client.post(reverse("exams:start_mock", args=[self.m1.id]), HTTP_HOST="localhost")
        r = self.client.post(reverse("exams:start_mock", args=[self.m2.id]), HTTP_HOST="localhost")
        self.assertRedirects(r, reverse("exams:dashboard"), fetch_redirect_response=False)
        self.assertFalse(ExamSession.objects.filter(student=student, mock_exam=self.m2).exists())

    def test_pro_does_not_unlock_a_second_mock(self):
        # Pro is practice-only now — it must NOT let a student start a 2nd mock.
        student = self._student(pro=True, tg=900002)
        self.client.post(reverse("exams:start_mock", args=[self.m1.id]), HTTP_HOST="localhost")
        r = self.client.post(reverse("exams:start_mock", args=[self.m2.id]), HTTP_HOST="localhost")
        self.assertRedirects(r, reverse("exams:dashboard"), fetch_redirect_response=False)
        self.assertFalse(ExamSession.objects.filter(student=student, mock_exam=self.m2).exists())

    def test_enrollment_unlocks_a_second_mock_for_a_free_student(self):
        student = self._student(tg=900003)
        self.client.post(reverse("exams:start_mock", args=[self.m1.id]), HTTP_HOST="localhost")
        Enrollment.objects.create(student=student, mock_exam=self.m2)
        self.client.post(reverse("exams:start_mock", args=[self.m2.id]), HTTP_HOST="localhost")
        self.assertTrue(ExamSession.objects.filter(student=student, mock_exam=self.m2).exists())

    def test_admin_make_pro_action_unlocks_everything(self):
        student = self._student(tg=900004)
        User = get_user_model()
        User.objects.create_superuser("boss6", "b6@example.com", "pw-12345-xyz")
        admin = Client()
        admin.force_login(User.objects.get(username="boss6"))
        admin.post("/admin/exams/student/", {
            "action": "make_pro", "_selected_action": [str(student.pk)],
        }, HTTP_HOST="localhost")
        student.refresh_from_db()
        self.assertTrue(student.is_pro)
        self.assertIsNotNone(student.pro_since)


class VoucherTests(TestCase):
    """A school voucher grants full access: unlimited practice AND every mock."""

    def setUp(self):
        self.client = Client()
        self.m1 = self._mock("M1")
        self.m2 = self._mock("M2")

    def _mock(self, title):
        lt = ListeningTest.objects.create(title="L", password="p", extracted_data=L_DATA)
        rt = ReadingTest.objects.create(title="R", password="p", extracted_data=R_DATA)
        wp = WritingPrompt.objects.create(title="W", task1_question="q", task2_question="q")
        return MockExam.objects.create(
            title=title, published=True, listening_test=lt, reading_test=rt, writing_prompt=wp)

    def _student(self, tg=910001):
        User = get_user_model()
        u = User.objects.create_user(username=f"tg{tg}", is_active=True)
        u.set_unusable_password(); u.save()
        s = Student.objects.create(user=u, full_name="Voucher Stu", telegram_id=tg)
        self.client.force_login(u)
        return s

    def test_redeem_grants_full_access_and_unlocks_all_mocks(self):
        from exams.models import Voucher
        student = self._student()
        Voucher.objects.create(code="WKLC2026", label="Cohort")
        # Use the one free mock, so m2 would normally be locked.
        self.client.post(reverse("exams:start_mock", args=[self.m1.id]), HTTP_HOST="localhost")
        # Redeem (case-insensitive).
        r = self.client.post(reverse("exams:redeem_voucher"), {"code": "wklc2026"}, HTTP_HOST="localhost")
        self.assertRedirects(r, reverse("exams:dashboard"), fetch_redirect_response=False)
        student.refresh_from_db()
        self.assertTrue(student.full_access)
        # m2 is now startable despite the free mock being used.
        self.client.post(reverse("exams:start_mock", args=[self.m2.id]), HTTP_HOST="localhost")
        self.assertTrue(ExamSession.objects.filter(student=student, mock_exam=self.m2).exists())

    def test_invalid_code_grants_nothing(self):
        student = self._student(tg=910002)
        self.client.post(reverse("exams:redeem_voucher"), {"code": "nope"}, HTTP_HOST="localhost")
        student.refresh_from_db()
        self.assertFalse(student.full_access)

    def test_maxed_out_voucher_is_not_redeemable(self):
        from exams.models import Voucher, VoucherRedemption
        student = self._student(tg=910003)
        v = Voucher.objects.create(code="ONE", max_uses=1)
        VoucherRedemption.objects.create(voucher=v, student=Student.objects.create(full_name="Other"))
        self.client.post(reverse("exams:redeem_voucher"), {"code": "ONE"}, HTTP_HOST="localhost")
        student.refresh_from_db()
        self.assertFalse(student.full_access)

    def test_full_access_unlocks_practice_beyond_the_first(self):
        from exams.models import Voucher
        student = self._student(tg=910004)
        lt = ListeningTest.objects.create(title="L1", password="p", extracted_data=L_DATA,
                                          status=ListeningTest.Status.GENERATED, published=True)
        SkillAttempt.objects.create(student=student, skill="listening", listening_test=lt, completed=True)
        Voucher.objects.create(code="FULL")
        self.client.post(reverse("exams:redeem_voucher"), {"code": "FULL"}, HTTP_HOST="localhost")
        student.refresh_from_db()
        from exams.portal import _skill_unlocked
        self.assertTrue(_skill_unlocked(student, "listening"))   # unlocked despite a used attempt


class PaymentFlowTests(TestCase):
    """Bot-confirmed Pro upgrade: student starts it, sends a receipt to the bot,
    an admin approves it (in Telegram or the admin) -> Pro is granted."""

    def setUp(self):
        self.client = Client()

    def _student(self, tg=900001, pro=False):
        User = get_user_model()
        u = User.objects.create_user(username=f"tg{tg}", is_active=True)
        u.set_unusable_password(); u.save()
        s = Student.objects.create(user=u, full_name="Payer", telegram_id=tg, is_pro=pro)
        self.client.force_login(u)
        return s

    @override_settings(TELEGRAM_BOT_TOKEN="x", PRO_PRICE="99 000", PAYMENT_CARD="8600 1234 5678 9012")
    def test_start_pro_payment_opens_request_and_dms_instructions(self):
        from exams.models import PaymentRequest
        from exams.services import telegram as tg
        student = self._student()
        with patch.object(tg, "notify_async") as mock_notify:
            r = self.client.post(reverse("exams:start_pro_payment"), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        pr = PaymentRequest.objects.get(student=student)
        self.assertEqual(pr.status, PaymentRequest.Status.AWAITING)
        self.assertTrue(mock_notify.called)
        chat_id, text = mock_notify.call_args[0][0][0]
        self.assertEqual(chat_id, 900001)
        self.assertIn("8600 1234 5678 9012", text)

    @override_settings(TELEGRAM_BOT_TOKEN="x", TELEGRAM_ADMIN_CHAT_ID="555")
    def test_receipt_photo_moves_to_review_and_pings_admin(self):
        from exams.models import PaymentRequest
        from exams.services import telegram as tg
        student = self._student(tg=900002)
        pr = PaymentRequest.objects.create(student=student, purpose="pro", amount="99 000")
        with patch.object(tg, "_call") as mock_call:
            tg.process_update({"message": {
                "from": {"id": 900002}, "chat": {"id": 900002},
                "photo": [{"file_id": "small"}, {"file_id": "BIG"}],
            }})
        pr.refresh_from_db()
        self.assertEqual(pr.status, PaymentRequest.Status.REVIEW)
        self.assertEqual(pr.receipt_file_id, "BIG")
        # The admin got a sendPhoto with Approve/Reject buttons.
        methods = [c.args[0] for c in mock_call.call_args_list]
        self.assertIn("sendPhoto", methods)

    @override_settings(TELEGRAM_BOT_TOKEN="x", TELEGRAM_ADMIN_CHAT_ID="555")
    def test_admin_approve_callback_grants_pro(self):
        from exams.models import PaymentRequest
        from exams.services import telegram as tg
        student = self._student(tg=900003)
        pr = PaymentRequest.objects.create(
            student=student, purpose="pro", amount="99 000", status=PaymentRequest.Status.REVIEW)
        with patch.object(tg, "_call"):
            tg.process_update({"callback_query": {
                "id": "cq1", "data": f"pay:ok:{pr.id}",
                "from": {"id": 555}, "message": {"chat": {"id": 555}, "message_id": 7},
            }})
        pr.refresh_from_db(); student.refresh_from_db()
        self.assertEqual(pr.status, PaymentRequest.Status.APPROVED)
        self.assertTrue(student.is_pro)

    @override_settings(TELEGRAM_BOT_TOKEN="x", TELEGRAM_ADMIN_CHAT_ID="555")
    def test_non_admin_cannot_approve(self):
        from exams.models import PaymentRequest
        from exams.services import telegram as tg
        student = self._student(tg=900004)
        pr = PaymentRequest.objects.create(
            student=student, purpose="pro", status=PaymentRequest.Status.REVIEW)
        with patch.object(tg, "_call"):
            tg.process_update({"callback_query": {
                "id": "cq2", "data": f"pay:ok:{pr.id}",
                "from": {"id": 111}, "message": {"chat": {"id": 111}, "message_id": 7},
            }})
        pr.refresh_from_db(); student.refresh_from_db()
        self.assertEqual(pr.status, PaymentRequest.Status.REVIEW)   # untouched
        self.assertFalse(student.is_pro)

    def _mock(self, title="M"):
        lt = ListeningTest.objects.create(title="L", password="p", extracted_data=L_DATA)
        rt = ReadingTest.objects.create(title="R", password="p", extracted_data=R_DATA)
        wp = WritingPrompt.objects.create(title="W", task1_question="q", task2_question="q")
        return MockExam.objects.create(
            title=title, published=True, listening_test=lt, reading_test=rt, writing_prompt=wp)

    @override_settings(TELEGRAM_BOT_TOKEN="x", TELEGRAM_ADMIN_CHAT_ID="555", MOCK_PRICE="50 000")
    def test_mock_payment_approval_enrolls_the_student(self):
        from exams.models import Enrollment, PaymentRequest
        from exams.services import telegram as tg
        student = self._student(tg=900010)
        mock = self._mock("Bought")
        # Used the free mock elsewhere, so `mock` is locked and needs paying for.
        ExamSession.objects.create(student=student, mock_exam=self._mock("Free one"))
        with patch.object(tg, "notify_async"):
            self.client.post(reverse("exams:start_mock_payment", args=[mock.id]), HTTP_HOST="localhost")
        pr = PaymentRequest.objects.get(student=student, mock_exam=mock)
        self.assertEqual(pr.purpose, PaymentRequest.Purpose.MOCK)
        with patch.object(tg, "_call"):
            tg.process_update({"callback_query": {
                "id": "c", "data": f"pay:ok:{pr.id}",
                "from": {"id": 555}, "message": {"chat": {"id": 555}, "message_id": 1}}})
        self.assertTrue(Enrollment.objects.filter(student=student, mock_exam=mock).exists())

    @override_settings(TELEGRAM_BOT_TOKEN="x", TELEGRAM_ADMIN_CHAT_ID="555")
    def test_offline_payment_approval_confirms_booking(self):
        from datetime import date, time, timedelta
        from exams.models import OfflineBooking, OfflineExam, PaymentRequest
        from exams.services import telegram as tg
        student = self._student(tg=900011)
        exam = OfflineExam.objects.create(
            venue="V", date=date.today() + timedelta(days=3), start_time=time(10, 0), price="UZS 150,000")
        booking = OfflineBooking.objects.create(exam=exam, student=student)
        pr = PaymentRequest.objects.create(
            student=student, purpose=PaymentRequest.Purpose.OFFLINE, offline_booking=booking,
            amount="UZS 150,000", status=PaymentRequest.Status.REVIEW)
        with patch.object(tg, "_call"):
            tg.process_update({"callback_query": {
                "id": "c", "data": f"pay:ok:{pr.id}",
                "from": {"id": 555}, "message": {"chat": {"id": 555}, "message_id": 1}}})
        booking.refresh_from_db()
        self.assertTrue(booking.confirmed)


class SpeakingBookingTests(TestCase):
    """Pro students book a Speaking slot; the examiner records the band, which
    then shows on the student's page. Free students are prompted to upgrade."""

    def setUp(self):
        self.client = Client()

    def _student(self, pro=False, tg=800001):
        User = get_user_model()
        user = User.objects.create_user(username=f"tg{tg}", is_active=True)
        user.set_unusable_password()
        user.save()
        student = Student.objects.create(user=user, full_name="Sp", telegram_id=tg, is_pro=pro)
        self.client.force_login(user)
        return student

    def _slot(self, days=2, capacity=1):
        from django.utils import timezone
        from datetime import timedelta
        return SpeakingSlot.objects.create(
            starts_at=timezone.now() + timedelta(days=days), mode="online", capacity=capacity,
        )

    @override_settings(TELEGRAM_BOT_TOKEN="x", SPEAKING_PRICE="15 000 UZS")
    def test_booking_a_slot_opens_a_speaking_payment(self):
        from exams.models import PaymentRequest
        from exams.services import telegram as tg
        student = self._student(pro=False)   # everyone pays now, Pro or not
        slot = self._slot()
        with patch.object(tg, "notify_async"):
            r = self.client.post(reverse("exams:speaking"), {"slot_id": slot.id}, HTTP_HOST="localhost")
        booking = SpeakingBooking.objects.get(slot=slot, student=student)
        self.assertFalse(booking.confirmed)                       # pending until paid
        pr = PaymentRequest.objects.get(student=student, purpose=PaymentRequest.Purpose.SPEAKING)
        self.assertEqual(pr.speaking_booking_id, booking.id)
        self.assertEqual(pr.amount, "15 000 UZS")

    def test_approving_the_payment_confirms_the_booking(self):
        from exams.models import PaymentRequest
        student = self._student(pro=False)
        slot = self._slot()
        booking = SpeakingBooking.objects.create(slot=slot, student=student)
        pr = PaymentRequest.objects.create(
            student=student, purpose=PaymentRequest.Purpose.SPEAKING, speaking_booking=booking)
        pr.grant()
        booking.refresh_from_db()
        self.assertTrue(booking.confirmed)

    def test_band_shows_once_the_examiner_records_it(self):
        student = self._student(pro=True)
        slot = self._slot()
        booking = SpeakingBooking.objects.create(slot=slot, student=student, confirmed=True)
        r = self.client.get(reverse("exams:speaking"), HTTP_HOST="localhost")
        self.assertContains(r, "Booked")
        booking.band = Decimal("7.0")
        booking.save()
        r = self.client.get(reverse("exams:speaking"), HTTP_HOST="localhost")
        self.assertContains(r, "Band 7.0")

    def test_a_full_slot_cannot_be_booked(self):
        student = self._student(pro=True)
        other = Student.objects.create(full_name="Other")
        slot = self._slot(capacity=1)
        SpeakingBooking.objects.create(slot=slot, student=other)   # slot now full
        r = self.client.post(reverse("exams:speaking"), {"slot_id": slot.id}, HTTP_HOST="localhost")
        self.assertContains(r, "filled up")
        self.assertFalse(SpeakingBooking.objects.filter(slot=slot, student=student).exists())

    @override_settings(TELEGRAM_BOT_TOKEN="x", SITE_URL="https://wunderkindlc.uz")
    def test_recording_speaking_band_notifies_student(self):
        from exams.services import telegram as tg
        student = self._student(pro=True, tg=800055)
        slot = self._slot()
        booking = SpeakingBooking.objects.create(slot=slot, student=student)
        boss = get_user_model().objects.create_superuser("boss8", "b8@example.com", "pw-12345-xyz")
        admin = Client(); admin.force_login(boss)
        with patch.object(tg, "notify_async") as mock_notify:
            admin.post(f"/admin/exams/speakingbooking/{booking.id}/change/", {
                "slot": slot.id, "student": student.id, "band": "7.0", "feedback": "", "_save": "Save",
            }, HTTP_HOST="localhost")
        booking.refresh_from_db()
        self.assertEqual(str(booking.band), "7.0")
        self.assertTrue(mock_notify.called)
        self.assertEqual(mock_notify.call_args[0][0][0][0], 800055)   # chat id


class PortalPracticeTests(TestCase):
    """Single-skill practice: catalogue -> take -> instant result; first of each
    skill free, the rest Pro."""

    def setUp(self):
        self.client = Client()
        self.l1 = ListeningTest.objects.create(title="L1", password="p", extracted_data=L_DATA, status=ListeningTest.Status.GENERATED, published=True)
        self.l2 = ListeningTest.objects.create(title="L2", password="p", extracted_data=L_DATA, status=ListeningTest.Status.GENERATED, published=True)
        self.r1 = ReadingTest.objects.create(title="R1", password="p", extracted_data=R_DATA, status=ReadingTest.Status.GENERATED, published=True)
        self.wp = WritingPrompt.objects.create(title="WP1", task1_question="Describe", task2_question="Discuss", published=True)

    def _student(self, pro=False, tg=700001):
        User = get_user_model()
        u = User.objects.create_user(username=f"tg{tg}", is_active=True)
        u.set_unusable_password(); u.save()
        s = Student.objects.create(user=u, full_name="Prac", telegram_id=tg, is_pro=pro)
        self.client.force_login(u)
        return s

    def test_catalog_lists_tests_first_free(self):
        self._student()
        r = self.client.get(reverse("exams:practice_catalog"), HTTP_HOST="localhost")
        for t in ("L1", "R1", "WP1"):
            self.assertContains(r, t)
        self.assertContains(r, "first Listening, Reading and Writing are free")
        self.assertNotContains(r, "🔒 Pro")
        # The catalogue must never be served stale from cache (it holds per-student
        # state and CSRF forms) — otherwise old pages 404 on start.
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        # Each skill's Start must POST to its OWN start endpoint. Regression: a
        # `writing` context list leaked into the pane's `{% if writing %}` flag,
        # so every card pointed at the writing endpoint (Listening/Reading → 404
        # or the wrong task).
        self.assertContains(r, reverse("exams:practice_start", args=["listening", self.l1.id]))
        self.assertContains(r, reverse("exams:practice_start", args=["reading", self.r1.id]))
        self.assertContains(r, reverse("exams:practice_writing_start", args=[self.wp.id]))

    def test_offline_page_requires_login(self):
        r = self.client.get(reverse("exams:offline"), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 302)   # login_required bounces anon users
        self.assertIn(reverse("exams:login"), r.headers["Location"])

    def test_offline_list_shows_available_exams(self):
        from datetime import date, time, timedelta
        from exams.models import OfflineExam
        self._student()
        OfflineExam.objects.create(
            venue="Amir Temur Branch — Morning shift", date=date.today() + timedelta(days=3),
            start_time=time(10, 0), price="UZS 150,000", capacity=20)
        r = self.client.get(reverse("exams:offline"), HTTP_HOST="localhost")
        self.assertContains(r, "Available exams")
        self.assertContains(r, "Amir Temur Branch — Morning shift")
        self.assertContains(r, "UZS 150,000")
        self.assertContains(r, "Book now")

    def test_offline_booking_creates_a_reservation(self):
        from datetime import date, datetime, time, timedelta
        from django.utils import timezone as tz
        from exams.models import OfflineExam, OfflineSpeakingSlot, OfflineBooking
        student = self._student()
        exam = OfflineExam.objects.create(
            venue="Chilonzor Branch", date=date.today() + timedelta(days=5),
            start_time=time(9, 0), price="UZS 150,000", capacity=2)
        slot = OfflineSpeakingSlot.objects.create(
            exam=exam, starts_at=tz.make_aware(datetime.combine(exam.date, time(16, 0))))

        # Must agree to terms.
        r = self.client.post(reverse("exams:offline_book", args=[exam.id]),
                             {"speaking_slot": slot.id}, HTTP_HOST="localhost")
        self.assertContains(r, "agree to the terms")
        self.assertFalse(OfflineBooking.objects.filter(exam=exam, student=student).exists())

        # Agree + pick a speaking slot -> a reservation held, pending payment.
        r = self.client.post(reverse("exams:offline_book", args=[exam.id]),
                             {"agree": "1", "speaking_slot": slot.id}, HTTP_HOST="localhost")
        booking = OfflineBooking.objects.get(exam=exam, student=student)
        self.assertEqual(booking.speaking_slot_id, slot.id)
        self.assertFalse(booking.confirmed)   # only confirmed once payment is approved
        self.assertRedirects(r, reverse("exams:offline_booked", args=[booking.id]),
                             fetch_redirect_response=False)
        page = self.client.get(reverse("exams:offline_booked", args=[booking.id]), HTTP_HOST="localhost")
        self.assertContains(page, "pay to confirm")
        self.assertContains(page, "Chilonzor Branch")

    def test_listening_take_scores_and_shows_result(self):
        student = self._student()
        r = self.client.post(reverse("exams:practice_start", args=["listening", self.l1.id]), HTTP_HOST="localhost")
        attempt = SkillAttempt.objects.get(student=student, listening_test=self.l1)
        self.assertRedirects(r, reverse("exams:skill_take", args=[attempt.id]), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("exams:skill_take", args=[attempt.id]), HTTP_HOST="localhost").status_code, 200)
        sub = self.client.post(
            reverse("exams:practice_skill_submit"),
            data=json.dumps({"answers": {"1": "cat", "2": "dog", "3": "a"}}),
            content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(sub.status_code, 200)
        attempt.refresh_from_db()
        self.assertTrue(attempt.completed)
        self.assertEqual((attempt.score, attempt.total), (3, 3))
        self.assertContains(self.client.get(reverse("exams:practice_result", args=[attempt.id]), HTTP_HOST="localhost"), "3/3")

    def test_second_test_locks_for_free_student(self):
        student = self._student()
        SkillAttempt.objects.create(student=student, skill="listening", listening_test=self.l1, completed=True)
        self.assertContains(self.client.get(reverse("exams:practice_catalog"), HTTP_HOST="localhost"), "🔒 Pro")
        self.client.post(reverse("exams:practice_start", args=["listening", self.l2.id]), HTTP_HOST="localhost")
        self.assertFalse(SkillAttempt.objects.filter(student=student, listening_test=self.l2).exists())

    def test_pro_student_can_take_any(self):
        student = self._student(pro=True, tg=700002)
        SkillAttempt.objects.create(student=student, skill="listening", listening_test=self.l1, completed=True)
        self.client.post(reverse("exams:practice_start", args=["listening", self.l2.id]), HTTP_HOST="localhost")
        self.assertTrue(SkillAttempt.objects.filter(student=student, listening_test=self.l2).exists())

    def _fake_mark(self, task_type, question, body, wc, image=None, provider="claude"):
        first = "Task Achievement" if task_type == "task1_academic" else "Task Response"
        return {
            "overall_band": 6.0, "examiner_note": "Good structure overall.",
            "criteria": [
                {"name": first, "band": 6.0, "summary": "Addresses the task.",
                 "strengths": ["Clear introduction"], "issues": [{"quote": "aaa", "problem": "vague", "fix": "be specific"}]},
                {"name": "Coherence and Cohesion", "band": 6.0, "summary": "Organised.", "strengths": [], "issues": []},
                {"name": "Lexical Resource", "band": 6.5, "summary": "Adequate.", "strengths": [], "issues": []},
                {"name": "Grammatical Range and Accuracy", "band": 6.0, "summary": "Mixed.", "strengths": [], "issues": []},
            ],
        }

    def test_writing_practice_page_has_copy_paste_lockout(self):
        student = self._student(tg=700099)
        self.client.post(reverse("exams:practice_writing_start", args=[self.wp.id]), HTTP_HOST="localhost")
        attempt = SkillAttempt.objects.get(student=student, writing_prompt=self.wp)
        r = self.client.get(reverse("exams:practice_writing_take", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'onpaste="return false;"')
        self.assertContains(r, '["copy", "cut", "paste", "drop", "dragstart"]')

    @override_settings(ANTHROPIC_API_KEY="x")
    def test_writing_practice_gives_structured_examiner_feedback(self):
        from exams import portal
        from exams.services import writing_examiner as examiner
        student = self._student(tg=700003)
        self.client.post(reverse("exams:practice_writing_start", args=[self.wp.id]), HTTP_HOST="localhost")
        attempt = SkillAttempt.objects.get(student=student, writing_prompt=self.wp)
        sub = self.client.post(
            reverse("exams:practice_writing_submit"),
            data=json.dumps({"task1_text": "aaa words", "task2_text": "bbb words"}),
            content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(sub.status_code, 200)
        attempt.refresh_from_db()
        self.assertTrue(attempt.completed)
        # Marking is async — the result page shows the "assessing…" state first.
        page = self.client.get(reverse("exams:practice_result", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertContains(page, "being assessed")
        # Run the background marking inline (the daemon thread can't see the test's
        # uncommitted rows), then the structured feedback renders.
        with patch.object(examiner, "mark_essay", side_effect=self._fake_mark):
            portal._mark_writing_attempt(attempt)
        attempt.refresh_from_db()
        self.assertIsNotNone(attempt.band)
        self.assertIn("task1", attempt.ai_detail)
        self.assertIn("Good structure", attempt.ai_feedback)
        page = self.client.get(reverse("exams:practice_result", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertContains(page, "Task Achievement")
        self.assertContains(page, "be specific")   # the quoted fix is rendered

    @override_settings(ANTHROPIC_API_KEY="x")
    def test_no_rewrite_offer_when_already_band7(self):
        student = self._student(tg=700005)
        self.client.post(reverse("exams:practice_writing_start", args=[self.wp.id]), HTTP_HOST="localhost")
        attempt = SkillAttempt.objects.get(student=student, writing_prompt=self.wp)
        t1 = self._fake_mark("task1_academic", "", "x", 1); t1["overall_band"] = 7.5
        t2 = self._fake_mark("task2", "", "y", 1); t2["overall_band"] = 8.0
        attempt.ai_detail = {"task1": t1, "task2": t2}
        attempt.task1_text = "x"; attempt.task2_text = "y"; attempt.completed = True; attempt.save()
        page = self.client.get(reverse("exams:practice_result", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertNotContains(page, "Band-7 rewrite")   # already 7+ — no offer

    @override_settings(ANTHROPIC_API_KEY="x")
    def test_band7_rewrite_on_demand(self):
        from exams.services import writing_examiner as examiner
        student = self._student(tg=700004)
        self.client.post(reverse("exams:practice_writing_start", args=[self.wp.id]), HTTP_HOST="localhost")
        attempt = SkillAttempt.objects.get(student=student, writing_prompt=self.wp)
        attempt.task1_text = "aaa"; attempt.task2_text = "bbb"; attempt.completed = True
        attempt.ai_detail = {  # marking already done — the rewrite button follows it
            "task1": self._fake_mark("task1_academic", "", "aaa", 2),
            "task2": self._fake_mark("task2", "", "bbb", 2),
        }
        attempt.save()
        fake = {"improved_essay": "A markedly better essay.",
                "changes": [{"aspect": "Lexical", "before": "aaa", "after": "eloquent phrasing", "why": "stronger word choice"}]}
        with patch.object(examiner, "rewrite_to_band7", return_value=fake):
            r = self.client.post(reverse("exams:practice_rewrite", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        attempt.refresh_from_db()
        self.assertIn("rewrite1", attempt.ai_detail)
        page = self.client.get(reverse("exams:practice_result", args=[attempt.id]), HTTP_HOST="localhost")
        self.assertContains(page, "markedly better essay")


class WritingAITests(TestCase):
    """AI Writing assessment is a SUGGESTION for the examiner — stored separately,
    never applied automatically, never shown to the student."""

    FAKE = ('{"task1_band": 6.0, "task2_band": 6.5, "task1_feedback": "Good overview.", '
            '"task2_feedback": "Clear position.", "summary": "Solid mid-band work."}')

    def setUp(self):
        self.exam = _make_exam()
        self.student = Student.objects.create(full_name="Essay Writer")
        self.session = ExamSession.objects.create(student=self.student, mock_exam=self.exam)
        self.writing = WritingResult.objects.create(
            session=self.session,
            task1_text="The chart shows an upward trend over the decade.",
            task2_text="I firmly believe the benefits outweigh the drawbacks.",
            task1_word_count=160, task2_word_count=260,
        )

    def test_supervised_sitting_keeps_ai_as_suggestion_only(self):
        from exams.services import writing_ai
        # A supervised sitting (the /exam flow) — the instructor accepts by hand.
        self.session.sitting = Sitting.objects.get(mock_exam=self.exam)
        self.session.save(update_fields=["sitting"])
        with patch.object(writing_ai, "_call_model", return_value=self.FAKE):
            writing_ai.assess_writing(self.writing)
        self.writing.refresh_from_db()
        self.assertEqual(self.writing.ai_task1_band, Decimal("6.0"))
        self.assertEqual(self.writing.ai_task2_band, Decimal("6.5"))
        self.assertIn("Solid mid-band", self.writing.ai_feedback)
        self.assertIsNotNone(self.writing.ai_assessed_at)
        # The examiner's real bands are untouched — it's only a suggestion here.
        self.assertIsNone(self.writing.task1_band)

    def test_self_serve_mock_auto_accepts_ai_bands(self):
        from exams.services import writing_ai
        # No sitting -> self-serve online mock: the AI band becomes the real band
        # with no instructor step, so the student sees it immediately.
        self.assertIsNone(self.session.sitting_id)
        with patch.object(writing_ai, "_call_model", return_value=self.FAKE):
            writing_ai.assess_writing(self.writing)
        self.writing.refresh_from_db()
        self.assertEqual(self.writing.task1_band, Decimal("6.0"))
        self.assertEqual(self.writing.task2_band, Decimal("6.5"))
        fresh = ExamSession.objects.get(pk=self.session.pk)
        self.assertIsNotNone(fresh.writing_band)   # a real band now shows

    def _fake_mark(self, task_type, q, body, wc, image=None, provider="gemini"):
        first = "Task Achievement" if task_type == "task1_academic" else "Task Response"
        return {"overall_band": 6.5, "examiner_note": "Solid mid-band overall.", "criteria": [
            {"name": first, "band": 6.5, "summary": "Addresses the task.", "strengths": ["Clear"], "issues": [{"quote": "x", "problem": "vague", "fix": "specific"}]},
            {"name": "Coherence and Cohesion", "band": 6.0, "summary": "ok", "strengths": [], "issues": []},
            {"name": "Lexical Resource", "band": 7.0, "summary": "ok", "strengths": [], "issues": []},
            {"name": "Grammatical Range and Accuracy", "band": 6.5, "summary": "ok", "strengths": [], "issues": []},
        ]}

    @override_settings(ANTHROPIC_API_KEY="x")
    def test_structured_assess_stores_criteria_and_bands(self):
        from exams.services import writing_ai, writing_examiner
        with patch.object(writing_examiner, "mark_essay", side_effect=self._fake_mark):
            writing_ai.structured_assess(self.writing)
        self.writing.refresh_from_db()
        self.assertIn("task1", self.writing.ai_detail)
        self.assertIn("Task Achievement", str(self.writing.ai_detail))
        self.assertIsNotNone(self.writing.ai_task1_band)
        self.assertIn("Solid mid-band", self.writing.ai_feedback)

    @override_settings(ANTHROPIC_API_KEY="x")
    def test_mock_band7_rewrite_endpoint(self):
        from exams.services import writing_examiner
        User = get_user_model()
        u = User.objects.create_user(username="mockrw", is_active=True); u.set_unusable_password(); u.save()
        self.student.user = u; self.student.save(update_fields=["user"])
        self.session.results_published = True
        self.session.save(update_fields=["results_published"])
        self.writing.ai_detail = {"task1": self._fake_mark("task1_academic", "", "x", 1),
                                  "task2": self._fake_mark("task2", "", "y", 1)}
        self.writing.save(update_fields=["ai_detail"])
        client = Client(); client.force_login(u)
        fake = {"improved_essay": "A distinctly stronger essay.", "changes": []}
        with patch.object(writing_examiner, "rewrite_to_band7", return_value=fake):
            r = client.post(reverse("exams:mock_rewrite", args=[self.session.id]), HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.writing.refresh_from_db()
        self.assertIn("rewrite1", self.writing.ai_detail)

    def test_claude_backoff_retries_rate_limits_then_succeeds(self):
        import anthropic
        from exams.services import writing_examiner as we

        class Boom(anthropic.APIStatusError):
            def __init__(self, code): self.status_code = code

        calls = {"n": 0}

        class FakeMsgs:
            def create(self, **kw):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise Boom(429)          # rate-limited twice
                return "OK"

        class FakeClient:
            messages = FakeMsgs()

        with patch.object(we.time, "sleep", lambda *a: None):
            out = we._claude_create_with_backoff(FakeClient(), "sys", "content", 0.0)
        self.assertEqual(out, "OK")
        self.assertEqual(calls["n"], 3)       # succeeded on the third try

    def test_claude_backoff_gives_up_as_unavailable(self):
        import anthropic
        from exams.services import writing_examiner as we

        class Boom(anthropic.APIStatusError):
            def __init__(self, code): self.status_code = code

        class FakeMsgs:
            def create(self, **kw): raise Boom(529)   # always overloaded

        class FakeClient:
            messages = FakeMsgs()

        with patch.object(we.time, "sleep", lambda *a: None):
            with self.assertRaises(we.ExaminerUnavailable):
                we._claude_create_with_backoff(FakeClient(), "sys", "content", 0.0)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    def test_writing_submission_auto_triggers_assessment(self):
        from exams.services import writing_ai
        # Give the browser ownership of the session, like start_mock does.
        s = self.client.session
        s["exam_session_id"] = self.session.id
        s.save()
        with patch.object(writing_ai, "assess_writing_async") as mock_async:
            r = self.client.post(
                reverse("exams:submit", args=["writing"]),
                data=json.dumps({"session_id": self.session.id, "task1_text": "x", "task2_text": "y"}),
                content_type="application/json", HTTP_HOST="localhost",
            )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(mock_async.called)   # assessment kicked off automatically

    def test_self_serve_mock_publishes_results_immediately_without_speaking(self):
        # A self-serve online mock (session has no supervised sitting) scores
        # itself and shows results at once — no instructor Publish, no Speaking.
        self.assertIsNone(self.session.sitting_id)
        ListeningResult.objects.create(session=self.session, score=30, answers={})
        ReadingResult.objects.create(session=self.session, score=30, answers={})
        s = self.client.session
        s["exam_session_id"] = self.session.id
        s.save()
        r = self.client.post(
            reverse("exams:submit", args=["writing"]),
            data=json.dumps({"session_id": self.session.id, "task1_text": "x", "task2_text": "y"}),
            content_type="application/json", HTTP_HOST="localhost",
        )
        self.assertEqual(r.status_code, 200)
        self.session.refresh_from_db()
        self.assertTrue(self.session.results_published)   # instant, no Publish step

        user = get_user_model().objects.create_user(username="selfserve", is_active=True)
        user.set_unusable_password(); user.save()
        self.student.user = user; self.student.save(update_fields=["user"])
        self.client.force_login(user)
        page = self.client.get(reverse("exams:result", args=[self.session.id]), HTTP_HOST="localhost")
        self.assertContains(page, "Overall Band Score")
        self.assertContains(page, 'data-skill="listening"')
        self.assertNotContains(page, 'data-skill="speaking"')   # no Speaking tab
        self.assertNotContains(page, 'id="panel-speaking"')

    def test_examiner_can_accept_the_ai_bands(self):
        from exams.services import writing_ai
        # Accepting by hand is the supervised-sitting flow (self-serve auto-accepts).
        self.session.sitting = Sitting.objects.get(mock_exam=self.exam)
        self.session.save(update_fields=["sitting"])
        with patch.object(writing_ai, "_call_model", return_value=self.FAKE):
            writing_ai.assess_writing(self.writing)   # what the auto-run stores
        self.writing.refresh_from_db()
        self.assertIsNone(self.writing.task2_band)     # suggestion only, not applied

        User = get_user_model()
        User.objects.create_superuser("boss5", "b5@example.com", "pw-12345-xyz")
        client = Client()
        client.force_login(User.objects.get(username="boss5"))
        client.post("/admin/exams/examsession/", {
            "action": "accept_ai_writing_bands",
            "_selected_action": [str(self.session.pk)],
        }, HTTP_HOST="localhost")
        self.writing.refresh_from_db()
        self.assertEqual(self.writing.task1_band, Decimal("6.0"))
        self.assertEqual(self.writing.task2_band, Decimal("6.5"))

    def test_writing_feedback_reaches_student_only_when_published(self):
        from exams.services import writing_ai
        with patch.object(writing_ai, "_call_model", return_value=self.FAKE):
            writing_ai.assess_writing(self.writing)
        self.writing.task1_band = Decimal("6.0")
        self.writing.task2_band = Decimal("6.5")
        self.writing.save()
        self.session.speaking_band = Decimal("7.0")
        self.session.status = ExamSession.Status.COMPLETED
        self.session.save()
        ListeningResult.objects.create(session=self.session, score=30, answers={})
        ReadingResult.objects.create(session=self.session, score=30, answers={})

        User = get_user_model()
        user = User.objects.create_user(username="essaywriter", is_active=True)
        user.set_unusable_password(); user.save()
        self.student.user = user
        self.student.save()
        client = Client()
        client.force_login(user)

        # Before publishing: the pending page, no feedback leaked.
        r = client.get(reverse("exams:result", args=[self.session.id]), HTTP_HOST="localhost")
        self.assertNotContains(r, "Solid mid-band")

        # Published: the Writing tab now shows the evaluation to the student.
        self.session.results_published = True
        self.session.save(update_fields=["results_published"])
        r = client.get(reverse("exams:result", args=[self.session.id]), HTTP_HOST="localhost")
        self.assertContains(r, "Overall Band Score")
        self.assertContains(r, "Solid mid-band")


class MultipleAcceptedAnswersTests(TestCase):
    """Real answer keys allow more than one spelling; scoring must honour that
    exactly as the key prints it, without inventing alternatives."""

    def test_slash_and_or_alternatives(self):
        self.assertTrue(is_correct("September", "September/Sept"))
        self.assertTrue(is_correct("sept", "September/Sept"))
        self.assertTrue(is_correct("color", "colour OR color"))
        self.assertTrue(is_correct("colour", "colour OR color"))

    def test_bracketed_words_are_optional(self):
        self.assertTrue(is_correct("library", "(the) library"))
        self.assertTrue(is_correct("the library", "(the) library"))

    def test_a_list_accepts_every_entry(self):
        self.assertTrue(is_correct("book", ["book", "books"]))
        self.assertTrue(is_correct("books", ["book", "books"]))
        self.assertFalse(is_correct("magazine", ["book", "books"]))

    def test_wrong_and_blank_answers_still_fail(self):
        self.assertFalse(is_correct("October", "September/Sept"))
        self.assertFalse(is_correct("", "September"))
        self.assertFalse(is_correct(None, "September"))

    def test_scoring_uses_the_alternatives(self):
        data = {"answer_key": {"1": "September/Sept", "2": "(the) library", "3": ["book", "books"]}}
        score, total = score_answers(data, {"1": "sept", "2": "the library", "3": "books"})
        self.assertEqual((score, total), (3, 3))


class ExamFlowGuardTests(TestCase):
    def setUp(self):
        self.exam = _make_exam()
        self.client = Client()
        self.client.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        self.client.post(reverse("exams:start"), {"full_name": "Ann", "consent": "on"})
        self.session = ExamSession.objects.get()

    def test_flow_goes_straight_into_listening(self):
        """No briefing/confirmation screen between the pretest and the exam."""
        fresh = Client()
        fresh.post(reverse("exams:home"), {"exam_code": "EXAM2026"})
        r = fresh.post(reverse("exams:start"), {"full_name": "Bob", "consent": "on"})
        session = ExamSession.objects.latest("started_at")
        self.assertRedirects(
            r, reverse("exams:listening", args=[session.id]), fetch_redirect_response=False
        )

    def test_second_start_without_reentering_code_is_refused(self):
        """The entry code is consumed at start, so pressing Back can't spawn a
        second session for the same student."""
        before = ExamSession.objects.count()
        r = self.client.post(reverse("exams:start"), {"full_name": "Dupe", "consent": "on"})
        self.assertRedirects(r, reverse("exams:home"))
        self.assertEqual(ExamSession.objects.count(), before)

    def test_finished_section_cannot_be_reopened(self):
        ListeningResult.objects.create(session=self.session, score=10, answers={})
        r = self.client.get(reverse("exams:listening", args=[self.session.id]))
        self.assertRedirects(
            r, reverse("exams:reading", args=[self.session.id]), fetch_redirect_response=False
        )

    def test_exam_pages_are_not_cacheable(self):
        """Without no-store the browser serves a finished paper from its
        back/forward cache and the redirect above never runs."""
        r = self.client.get(reverse("exams:listening", args=[self.session.id]))
        self.assertIn("no-store", r["Cache-Control"])


class ChooseTwoScoringTests(TestCase):
    """'Choose TWO/THREE' questions are scored as a set — the right letters in
    any order earn full marks. Previously a swap scored zero."""

    def _data(self):
        return {
            "parts": [{"part_number": 3, "blocks": [{
                "type": "multi_mcq", "text": "In which TWO areas...",
                "options": ["a", "b", "c", "d", "e"], "nums": [11, 12],
            }]}],
            "answer_key": {"11": "c", "12": "e"},
        }

    def test_right_letters_in_wrong_slots_still_full_marks(self):
        data = self._data()
        self.assertEqual(score_answers(data, {"11": "c", "12": "e"}), (2, 2))
        self.assertEqual(score_answers(data, {"11": "e", "12": "c"}), (2, 2))  # the old bug

    def test_one_correct_one_wrong_is_one_mark(self):
        self.assertEqual(score_answers(self._data(), {"11": "c", "12": "x"}), (1, 2))
        # A wrong letter that sorts before a correct one must still credit the correct.
        self.assertEqual(score_answers(self._data(), {"11": "e", "12": "x"}), (1, 2))

    def test_only_one_selected(self):
        self.assertEqual(score_answers(self._data(), {"11": "e"}), (1, 2))

    def test_both_wrong(self):
        self.assertEqual(score_answers(self._data(), {"11": "a", "12": "b"}), (0, 2))

    def test_partial_drill_scope(self):
        self.assertEqual(score_answers(self._data(), {"11": "e", "12": "c"}, include_nums=[11, 12]), (2, 2))
