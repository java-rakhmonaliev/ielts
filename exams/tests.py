import json
import re
from io import StringIO

from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from listening.models import ListeningTest
from reading.models import ReadingTest

from .models import (
    ExamSession,
    ListeningResult,
    MockExam,
    PracticeAttempt,
    PracticeDrill,
    ReadingResult,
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

    def test_actions_render_as_buttons(self):
        r = self.client.get("/admin/listening/listeningtest/", HTTP_HOST="localhost")
        body = r.content.decode()
        self.assertIn('data-wk-action="action_process"', body)
        self.assertIn("wk-action-btn", body)

    def test_djangos_own_action_controls_are_kept_for_its_javascript(self):
        """admin/js/actions.js dereferences button[name=index] without a null
        check and reads [name=action].value, so both must stay in the DOM even
        though the instructor only sees our buttons."""
        r = self.client.get("/admin/listening/listeningtest/", HTTP_HOST="localhost")
        body = r.content.decode()
        self.assertIn('name="index"', body)
        self.assertIn('name="action"', body)
        self.assertIn("wk-actions__native", body)

    def test_auto_written_records_stay_off_the_dashboard(self):
        r = self.client.get("/admin/", HTTP_HOST="localhost")
        body = r.content.decode()
        for hidden in ("/admin/exams/student/", "/admin/exams/listeningresult/",
                       "/admin/exams/readingresult/", "/admin/exams/practiceattempt/",
                       "/admin/auth/group/"):
            self.assertNotIn(hidden, body)
        # The things you actually act on are still there.
        self.assertIn("/admin/exams/mockexam/", body)
        self.assertIn("/admin/exams/examsession/", body)

    def test_hidden_records_are_still_reachable_directly(self):
        """Hidden from the index, not removed — links and inlines still work."""
        r = self.client.get("/admin/exams/student/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)

    def test_brand_mark_and_favicon_are_served(self):
        r = self.client.get("/admin/", HTTP_HOST="localhost")
        body = r.content.decode()
        self.assertIn("wk-logo", body)
        self.assertIn("favicon.png", body)

    def test_exam_sessions_open_as_a_folder_per_mock_test(self):
        """No mock selected -> a folder per mock (with a student count) and no
        student rows. Opening a folder -> the filtered table plus a way back."""
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        mock1 = MockExam.objects.create(
            title="Mock Test 1", password="c1", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        mock2 = MockExam.objects.create(
            title="Mock Test 2", password="c2", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )
        s1 = Student.objects.create(full_name="Aisha")
        s2 = Student.objects.create(full_name="Bek")
        ExamSession.objects.create(student=s1, mock_exam=mock1)
        ExamSession.objects.create(student=s2, mock_exam=mock1)
        ExamSession.objects.create(student=s1, mock_exam=mock2)

        landing = self.client.get("/admin/exams/examsession/", HTTP_HOST="localhost")
        body = landing.content.decode()
        self.assertIn("wk-folder", body)
        self.assertIn("Mock Test 1", body)
        self.assertIn("Mock Test 2", body)
        self.assertIn("2 students", body)   # Mock Test 1
        self.assertIn("1 student", body)    # Mock Test 2 (singular)
        # The landing is folders only, not the flat student list.
        self.assertNotIn("Aisha", body)

        opened = self.client.get(
            f"/admin/exams/examsession/?mock_exam__id__exact={mock1.pk}",
            HTTP_HOST="localhost",
        )
        obody = opened.content.decode()
        self.assertIn("Aisha", obody)             # this mock's students show
        self.assertIn("Bek", obody)
        self.assertNotIn("wk-folder", obody)      # not the folder grid
        self.assertIn("All mock tests", obody)    # a link back to the folders

    def test_open_folder_ranks_students_and_shows_a_distribution(self):
        listening = ListeningTest.objects.create(title="L", password="p", raw_pdf="x.pdf")
        reading = ReadingTest.objects.create(
            title="R", password="p", raw_pdf="x.pdf", extracted_data={"answer_key": {}}
        )
        prompt = WritingPrompt.objects.create(title="W", task1_question="q1", task2_question="q2")
        mock = MockExam.objects.create(
            title="Ranked Mock", password="c", listening_test=listening,
            reading_test=reading, writing_prompt=prompt,
        )

        def sit(name, l_raw, r_raw, speaking=None, t1=None, t2=None):
            s = ExamSession.objects.create(
                student=Student.objects.create(full_name=name),
                mock_exam=mock, speaking_band=speaking,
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
            f"/admin/exams/examsession/?mock_exam__id__exact={mock.pk}",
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
        r = self.client.post(reverse("exams:start"), {"full_name": "Bob", "consent": "on"})
        session = ExamSession.objects.latest("started_at")
        self.assertRedirects(
            r, reverse("exams:listening", args=[session.id]), fetch_redirect_response=False
        )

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
