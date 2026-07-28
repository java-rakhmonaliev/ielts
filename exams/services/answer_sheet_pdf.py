"""The per-student answer sheet an instructor hands to a candidate who queries
their mark.

One page (or more) per student per paper: every question, what they put, what
the key says, and the mark. Rows are built by exams.services.answer_sheet, which
defers to the scoring code, so the paper cannot disagree with the score that was
recorded.

Shares the results-report styling so the two documents read as one set.
"""

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from . import bands
from .answer_sheet import build_answer_sheet
from .results_pdf import (
    ACCENT,
    BODY_BOLD,
    BODY_FONT,
    BORDER,
    INK,
    PAPER,
    SUB,
    _styles,
)

CORRECT = colors.HexColor("#1D6A3A")
WRONG = colors.HexColor("#B91C1C")
WRONG_BG = colors.HexColor("#FBE9E7")

MARKS = {"correct": "✓", "partial": "~", "wrong": "✗", "blank": "–"}

# Writing has no key to mark against, so its part of the sheet is a faithful
# read-back of what the candidate wrote, under the band the examiner gave.
_TASK_META = ParagraphStyle(
    "wkTaskMeta", fontName=BODY_BOLD, fontSize=8.4, leading=11, textColor=INK,
    spaceBefore=6, spaceAfter=2,
)
_PROMPT = ParagraphStyle(
    "wkPrompt", fontName=BODY_FONT, fontSize=7.6, leading=10.5, textColor=SUB,
    spaceAfter=3,
)
_ESSAY = ParagraphStyle(
    "wkEssay", fontName=BODY_FONT, fontSize=9, leading=13.5, textColor=INK,
)


def _essay_paragraph(text):
    """The candidate's own words, XML-escaped and with their line breaks kept."""
    safe = escape(text or "")
    safe = safe.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")
    return Paragraph(safe or "<i>(no response submitted)</i>", _ESSAY)


def _writing_story(session, styles):
    """The Writing part of a student's sheet: each task's prompt, the band given,
    the word count, and the full text they wrote. Empty when no writing exists."""
    writing = getattr(session, "writing_result", None)
    if not writing:
        return []
    prompt = getattr(session.mock_exam, "writing_prompt", None)
    story = [
        Spacer(1, 10),
        Paragraph(
            f"WRITING — BAND {bands.fmt(session.writing_band)} (TASK 2 COUNTS DOUBLE)",
            styles["section"],
        ),
    ]
    tasks = (
        ("Task 1", getattr(prompt, "task1_question", "") or "",
         writing.task1_text, writing.task1_word_count, writing.task1_band),
        ("Task 2", getattr(prompt, "task2_question", "") or "",
         writing.task2_text, writing.task2_word_count, writing.task2_band),
    )
    for label, question, text, words, band in tasks:
        story.append(Paragraph(
            f"{label.upper()} — BAND {bands.fmt(band)} · {words} WORD{'' if words == 1 else 'S'}",
            _TASK_META,
        ))
        if question:
            story.append(Paragraph("<b>Prompt.</b> " + escape(question), _PROMPT))
        story.append(_essay_paragraph(text))
        story.append(Spacer(1, 4))
    return story


def _paper_table(rows, styles):
    """The question-by-question table for one paper."""
    head = ["Q", "", "Their answer", "Correct answer", "Mark"]
    body = [head]
    for row in rows:
        given = row["given"] or "(no answer)"
        body.append([
            row["label"],
            MARKS[row["status"]],
            Paragraph(given, styles["cell"]),
            Paragraph(row["correct"], styles["cell"]),
            f"{row['awarded']}/{row['possible']}",
        ])

    table = Table(body, colWidths=[13 * mm, 8 * mm, 68 * mm, 68 * mm, 15 * mm], repeatRows=1)
    style = [
        ("FONTNAME", (0, 0), (-1, 0), BODY_BOLD),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), SUB),
        ("BACKGROUND", (0, 0), (-1, 0), PAPER),
        ("TEXTCOLOR", (0, 1), (-1, -1), INK),
        ("FONTNAME", (0, 1), (1, -1), BODY_FONT),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("ALIGN", (4, 0), (4, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    # Colour the mark column, and tint anything not fully correct, so a
    # dispute can be walked through without reading every line.
    for index, row in enumerate(rows, start=1):
        if row["status"] == "correct":
            style.append(("TEXTCOLOR", (1, index), (1, index), CORRECT))
        else:
            style.append(("TEXTCOLOR", (1, index), (1, index), WRONG))
            style.append(("BACKGROUND", (0, index), (-1, index), WRONG_BG))
    table.setStyle(TableStyle(style))
    return table


def _session_story(session, styles):
    """Everything for one student: a heading, then a table per paper sat."""
    story = [Paragraph(session.student.full_name, styles["title"])]
    story.append(Paragraph(
        f"{session.mock_exam.title} · answer sheet", styles["subtitle"],
    ))

    papers = []
    for label, attr, test_attr, band in (
        ("Listening", "listening_result", "listening_test", session.listening_band),
        ("Reading", "reading_result", "reading_test", session.reading_band),
    ):
        result = getattr(session, attr, None)
        if not result:
            continue
        test = getattr(session.mock_exam, test_attr, None)
        rows = build_answer_sheet(getattr(test, "extracted_data", None), result.answers)
        if rows:
            papers.append((label, result, band, rows))

    writing_story = _writing_story(session, styles)

    if not papers and not writing_story:
        story.append(Paragraph(
            "This student has no marked Listening or Reading paper, and no Writing, on record.",
            styles["note"],
        ))
        return story

    for label, result, band, rows in papers:
        total = sum(row["possible"] for row in rows)
        story.append(Spacer(1, 8))
        story.append(Paragraph(
            f"{label.upper()} — {result.score}/{total} · BAND {bands.fmt(band)}",
            styles["section"],
        ))
        story.append(_paper_table(rows, styles))

    if papers:
        story.append(Spacer(1, 8))
        story.append(Paragraph(
            "<b>How to read this:</b> a tick means the mark was awarded. Where a key shows "
            "alternatives (\"September/Sept\"), any of them was accepted. A question spanning two "
            "numbers (e.g. 11–12) is a \"choose TWO\" question: it is marked as a set, so each correct "
            "option earns its mark whichever box it was put in, and the Mark column shows how many of "
            "the two were earned. Multiple-choice answers are shown as the letter and the option text.",
            styles["note"],
        ))

    story += writing_story
    return story


def build_answer_sheets_pdf(sessions, title="Answer sheets — Wunderkind Learning Centre"):
    """Render one answer sheet per session and return the PDF bytes."""
    styles = _styles()
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=14 * mm, rightMargin=14 * mm, topMargin=16 * mm, bottomMargin=14 * mm,
        title=title,
    )

    story = []
    sessions = list(sessions)
    for index, session in enumerate(sessions):
        if index:
            story.append(PageBreak())
        story += _session_story(session, styles)
    if not story:
        story = [Paragraph("No sessions selected.", styles["title"])]

    def _chrome(canvas, doc_):
        canvas.saveState()
        canvas.setFillColor(SUB)
        canvas.setFont(BODY_FONT, 7)
        canvas.drawString(14 * mm, 8 * mm, "Wunderkind Learning Centre · IELTS mock exam")
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, f"Page {doc_.page}")
        canvas.setStrokeColor(ACCENT)
        canvas.setLineWidth(1.2)
        canvas.line(14 * mm, A4[1] - 10 * mm, A4[0] - 14 * mm, A4[1] - 10 * mm)
        canvas.restoreState()

    doc.build(story, onFirstPage=_chrome, onLaterPages=_chrome)
    return buffer.getvalue()
