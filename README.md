# Wunderkind LC — IELTS Platform

A self-serve IELTS platform for **Wunderkind Learning Center**: students create an
account, sit realistic mock exams and single-skill practice, and get AI-marked
results — and instructors build those tests from ordinary PDF papers with almost
no manual retyping.

Live at **https://wunderkindlc.uz**.

---

## What it does

**For students**

- Sign up and log in **passwordlessly via Telegram** (phone verification through
  the bot — no passwords to manage).
- Sit a **full mock** (Listening → Reading → Writing) or a **mini mock**
  (Listening + Reading only, scored instantly) in a clean exam interface that
  works on a laptop or a phone.
- Take single-skill **practice** (Listening, Reading, or Writing — even a single
  part) with results shown straight away.
- Get **AI-marked Writing**: a structured examiner (four IELTS criteria with
  quoted issues and fixes) plus an optional **Band-7 rewrite** of the essay.
  Self-serve results appear immediately; supervised school sittings are reviewed
  by an instructor first.
- Book **Speaking** interviews and **CD Offline** (supervised, in-centre) exams.
- First mock/practice is free; **Pro** and per-mock access are paid by card and
  confirmed over Telegram (no payment gateway).

**For instructors**

- Upload a Listening or Reading **PDF**, click one button, and the platform reads
  the paper, pulls out every question and the answer key, and builds a
  ready-to-run test.
- Combine a Listening test, a Reading test, and a Writing prompt into a **Mock
  Exam** (leave Writing off for a mini mock), and publish it to students or run it
  as a supervised **Sitting** for a class.
- Review every attempt from the admin: per-question answer sheets, AI Writing
  analysis, band distributions, and a per-mock / per-sitting ranking.
- All media (listening audio, map/labelling images, Writing Task 1 charts) lives
  in S3 — nothing external to host.

---

## Tech

Django 6 · Postgres · Docker Compose · Caddy (HTTPS) · gunicorn · S3 media
(django-storages). AI: **Anthropic Claude** (Writing marking + optional PDF
extraction) and **Google Gemini** (PDF extraction). PDF parsing with PyMuPDF;
results PDFs with reportlab. Three apps: `exams` (accounts, mocks, practice,
payments, admin), `listening`, `reading`.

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
- **Student site:** http://127.0.0.1:8000/

You need an AI key for the "read the PDF" step — a free **Gemini** key
(https://aistudio.google.com/apikey) or an **Anthropic** key. An Anthropic key
also powers AI Writing marking. Everything else runs without keys; media stays on
local disk until you set `USE_S3=True`.

Run the tests with `python manage.py test`.

---

## Deployment

A single AWS EC2 box runs the stack in Docker Compose (Caddy → gunicorn → Postgres,
media on S3), provisioned with **Terraform** and deployed by **GitHub Actions** on
push to `main` (image built and pushed to GHCR, the box pulls it). See
[`docs/DEPLOY.md`](docs/DEPLOY.md) for the setup and [`docs/MIGRATION.md`](docs/MIGRATION.md)
for moving the whole thing between AWS accounts.

---

*A private tool for Wunderkind LC. Not affiliated with or endorsed by the IELTS
organisations (British Council, IDP, Cambridge).*
