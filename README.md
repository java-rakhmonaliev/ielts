# Wunderkind LC — IELTS Mock Test Platform

A private platform for **Wunderkind Learning Center** to run realistic IELTS mock
exams and give students focused practice — and to build those tests from ordinary
PDF papers with almost no manual retyping.

---

## What it does

**For students**

- Enter an exam code and their name, then sit a full timed mock — **Listening →
  Reading → Writing** — in one session, in a clean exam interface that works on a
  laptop or a phone.
- Or take a shorter **practice drill** (a single skill, or even a single part —
  e.g. just Reading Section 3) with results shown straight away.
- The full mock never shows a score; results go to the instructor to review.

**For instructors**

- Upload a Listening or Reading PDF, click one button, and the platform reads the
  paper, pulls out every question and the answer key, and builds a ready-to-run
  test.
- Add a Writing prompt, then combine Listening + Reading + Writing into a **Mock
  Exam** and share its code with students.
- Review every student's attempt in one place — scores, per-question breakdowns,
  and their Writing answers — from the admin dashboard.
- All media (listening audio, map/labelling images, Writing Task 1 images) is
  uploaded directly — no external image or file hosting needed.

---

## Getting started (local)

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then open .env and fill in the values
python manage.py migrate
python manage.py seed_admin        # creates the instructor login from .env
python manage.py runserver
```

- **Instructor admin:** http://127.0.0.1:8000/admin/
- **Student entry:** http://127.0.0.1:8000/

You'll need a Google Gemini API key (free at https://aistudio.google.com/apikey)
for the "read the PDF" step; everything else runs without any keys.

---

## Good to know

- **Two kinds of test.** A *Mock Exam* is the strict, full, timed exam (results
  are private, reviewed by you). A *Practice Drill* is a single skill or part with
  instant feedback for the student.
- **Building a test is one click.** Upload the PDF and press **Extract &
  Generate** — the platform reads it, checks that every question is accounted for,
  and produces the test. If anything looks off, it tells you exactly what to fix.
- **Distributing tests.** Generated tests reference their audio/images by a web
  address, so for real student use the platform should be running on a shared/
  hosted server (or cloud storage) rather than a laptop that isn't reachable.

---

*This is a private internal tool for Wunderkind LC. It is not affiliated with or
endorsed by the IELTS organisations.*
1