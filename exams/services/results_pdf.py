"""The ranked class results PDF an instructor hands to a parents' meeting.

Two sections, mirroring how a real cohort comes out:

* full results — every skill on record, ranked by overall band;
* partial results — anyone missing Speaking or a Writing task, listed without an
  overall band rather than given a misleading one.

Styled to match the platform: warm paper, near-black ink, one burnt-orange
accent, serif display over sans body.
"""

from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from . import bands

# Wunderkind palette
PAPER = colors.HexColor("#F7F6F2")
INK = colors.HexColor("#1A1917")
SUB = colors.HexColor("#6B6760")
ACCENT = colors.HexColor("#C8360A")
ACCENT_SUB = colors.HexColor("#F0E8E4")
BORDER = colors.HexColor("#D9D6CE")

# ReportLab's bundled fonts only — no font files to ship with the image.
DISPLAY_FONT = "Times-Roman"
BODY_FONT = "Helvetica"
BODY_BOLD = "Helvetica-Bold"


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "wkTitle", parent=base["Title"], fontName=DISPLAY_FONT, fontSize=22,
            leading=26, textColor=INK, alignment=TA_CENTER, spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "wkSubtitle", parent=base["Normal"], fontName=BODY_FONT, fontSize=9,
            leading=12, textColor=SUB, alignment=TA_CENTER, spaceAfter=10,
        ),
        "section": ParagraphStyle(
            "wkSection", parent=base["Heading2"], fontName=BODY_BOLD, fontSize=9,
            leading=12, textColor=ACCENT, spaceBefore=10, spaceAfter=6,
        ),
        "note": ParagraphStyle(
            "wkNote", parent=base["Normal"], fontName=BODY_FONT, fontSize=7.6,
            leading=10.5, textColor=SUB,
        ),
        "cell": ParagraphStyle(
            "wkCell", parent=base["Normal"], fontName=BODY_FONT, fontSize=8.4,
            leading=11, textColor=INK,
        ),
        # A Paragraph carries its own colour, which wins over the table's
        # TEXTCOLOR — so the header needs a light style of its own or it renders
        # near-black on the near-black header band.
        "cellHead": ParagraphStyle(
            "wkCellHead", parent=base["Normal"], fontName=BODY_BOLD, fontSize=7.4,
            leading=9.5, textColor=PAPER,
        ),
        "stat": ParagraphStyle(
            "wkStat", parent=base["Normal"], fontName=DISPLAY_FONT, fontSize=17,
            leading=19, textColor=ACCENT, alignment=TA_CENTER,
        ),
        "statLabel": ParagraphStyle(
            "wkStatLabel", parent=base["Normal"], fontName=BODY_FONT, fontSize=6.4,
            leading=8.5, textColor=SUB, alignment=TA_CENTER,
        ),
    }


def _row(session):
    """Everything the report needs about one session, bands already resolved."""
    listening = getattr(session, "listening_result", None)
    reading = getattr(session, "reading_result", None)
    writing = getattr(session, "writing_result", None)

    notes = []
    listening_band = session.listening_band
    reading_band = session.reading_band
    if listening and listening_band is None:
        notes.append("Listening score too low to convert")
    if reading and reading_band is None:
        notes.append("Reading score too low to convert")
    if session.speaking_band is None:
        notes.append("no Speaking")
    if writing:
        if writing.task1_band is None:
            notes.append("Task 1 not marked")
        if writing.task2_band is None:
            notes.append("Task 2 not marked")
    else:
        notes.append("no Writing submitted")

    return {
        "name": session.student.full_name,
        "listening_band": listening_band,
        "listening_raw": listening.score if listening else None,
        "reading_band": reading_band,
        "reading_raw": reading.score if reading else None,
        "speaking": session.speaking_band,
        "writing_band": writing.band if writing else None,
        "task1": writing.task1_band if writing else None,
        "task2": writing.task2_band if writing else None,
        "overall": session.overall_band,
        "notes": notes,
    }


def _skill_cell(band, raw, prefix):
    if raw is None:
        return "—"
    if band is None:
        return f"raw {raw} (too low)"
    return f"{bands.fmt(band)} ({prefix}{raw})"


def _stats_block(rows, styles):
    full = [r for r in rows if r["overall"] is not None]
    overalls = [r["overall"] for r in full]
    average = sum(overalls) / len(overalls) if overalls else None
    top = max(overalls) if overalls else None

    cells = [
        (str(len(rows)), "STUDENTS"),
        (str(len(full)), "FULL 4-SKILL RESULTS"),
        (f"~{average:.1f}" if average is not None else "—", "CLASS AVERAGE BAND"),
        (bands.fmt(top) if top is not None else "—", "TOP BAND ACHIEVED"),
    ]
    table = Table(
        [
            [Paragraph(v, styles["stat"]) for v, _ in cells],
            [Paragraph(l, styles["statLabel"]) for _, l in cells],
        ],
        colWidths=[42 * mm] * 4,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), ACCENT_SUB),
        ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 7),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
    ]))
    return table


def _full_table(rows, styles):
    header = ["#", "STUDENT", "LISTENING", "READING", "SPEAKING", "WRITING", "OVERALL"]
    data = [[Paragraph(h, styles["cellHead"]) for h in header]]

    for i, r in enumerate(rows, start=1):
        writing = bands.fmt(r["writing_band"])
        if r["task1"] is not None or r["task2"] is not None:
            writing += f" (T1 {bands.fmt(r['task1'])} / T2 {bands.fmt(r['task2'])})"
        data.append([
            Paragraph(str(i), styles["cell"]),
            Paragraph(r["name"], styles["cell"]),
            Paragraph(_skill_cell(r["listening_band"], r["listening_raw"], "L"), styles["cell"]),
            Paragraph(_skill_cell(r["reading_band"], r["reading_raw"], "R"), styles["cell"]),
            Paragraph(bands.fmt(r["speaking"]), styles["cell"]),
            Paragraph(writing, styles["cell"]),
            Paragraph(f"<b>{bands.fmt(r['overall'])}</b>", styles["cell"]),
        ])

    table = Table(
        data,
        # Sums to the 182mm of usable width between the page margins.
        colWidths=[8 * mm, 49 * mm, 23 * mm, 23 * mm, 19 * mm, 38 * mm, 22 * mm],
        repeatRows=1,
    )
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("TEXTCOLOR", (0, 0), (-1, 0), PAPER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), PAPER))
    table.setStyle(TableStyle(style))
    return table


def _partial_block(rows, styles):
    out = []
    for r in rows:
        line = (
            f"<b>{r['name']}</b> — "
            f"L {_skill_cell(r['listening_band'], r['listening_raw'], '')}, "
            f"R {_skill_cell(r['reading_band'], r['reading_raw'], '')}"
        )
        if r["speaking"] is not None:
            line += f", S {bands.fmt(r['speaking'])}"
        if r["writing_band"] is not None:
            line += f", W {bands.fmt(r['writing_band'])} (T1 {bands.fmt(r['task1'])} / T2 {bands.fmt(r['task2'])})"
        elif r["task1"] is not None:
            line += f", W T1 {bands.fmt(r['task1'])}, T2 not marked"
        out.append(Paragraph(line, styles["cell"]))
        if r["notes"]:
            out.append(Paragraph(" · ".join(r["notes"]), styles["note"]))
        out.append(Spacer(1, 4))
    return out


def build_results_pdf(sessions, title="Mock Test Results — Wunderkind Learning Centre", subtitle=""):
    """Render the ranked results report and return the PDF bytes."""
    rows = [_row(s) for s in sessions]
    full = sorted(
        [r for r in rows if r["overall"] is not None],
        key=lambda r: (-r["overall"], r["name"]),
    )
    partial = sorted([r for r in rows if r["overall"] is None], key=lambda r: r["name"])

    styles = _styles()
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
        title=title,
    )

    story = [Paragraph(title, styles["title"])]
    if subtitle:
        story.append(Paragraph(subtitle, styles["subtitle"]))
    story += [Spacer(1, 6), _stats_block(rows, styles), Spacer(1, 10)]

    story.append(Paragraph(
        "<b>How to read this:</b> Listening and Reading are raw scores out of 40, converted to bands "
        "with the standard Academic conversion scale. The writing band combines Task 1 and Task 2 using "
        "the official weighting (Task 2 counts double). Overall Band is the average of all four skills, "
        "shown only for students with a Speaking band and both Writing tasks marked. Because the "
        "raw-score conversion is an approximation, treat every band as a close estimate (±0.5), not an "
        "official score.",
        styles["note"],
    ))
    story.append(Spacer(1, 12))

    if full:
        story.append(Paragraph(
            "FULL RESULTS — RANKED BY OVERALL BAND (SPEAKING + BOTH WRITING TASKS ON RECORD)",
            styles["section"],
        ))
        story.append(_full_table(full, styles))
    else:
        story.append(Paragraph(
            "No student yet has all four skills recorded, so there is nothing to rank. "
            "Enter the Speaking band and both Writing task bands to produce the ranking.",
            styles["note"],
        ))

    if partial:
        if full:
            story.append(PageBreak())
        story.append(Paragraph(
            "PARTIAL RESULTS (MISSING SPEAKING AND/OR A WRITING TASK — NO OVERALL BAND)",
            styles["section"],
        ))
        story += _partial_block(partial, styles)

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
