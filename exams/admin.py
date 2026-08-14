from django import forms
from django.conf import settings
from django.contrib import admin
from django.db.models import Count
from django.utils import timezone
from django.contrib.auth.models import Group
from django.http import HttpResponse
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe


def _practice_url(slug):
    """The absolute student link for a drill. Uses SITE_URL when set (prod), so
    it's copy-pasteable; falls back to the bare path locally."""
    path = reverse("exams:practice", args=[slug])
    base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
    return base + path if base else path

from .services import bands
from .services.answer_sheet import build_answer_sheet
from .services.answer_sheet_pdf import build_answer_sheets_pdf
from .services.results_pdf import build_results_pdf

from .models import (
    Enrollment,
    ExamSession,
    ListeningResult,
    MockExam,
    OfflineBooking,
    OfflineExam,
    OfflineSpeakingSlot,
    PaymentRequest,
    PracticeAttempt,
    PracticeDrill,
    ReadingResult,
    Sitting,
    SpeakingBooking,
    SpeakingSlot,
    Student,
    Voucher,
    VoucherRedemption,
    WritingPrompt,
    WritingResult,
)

# `help_intro` on a ModelAdmin renders as an instruction panel at the top of
# that model's list page (see templates/admin/change_list.html).


@admin.register(MockExam)
class MockExamAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Mock exams</b> are the full test a student sits — Listening → Reading → Writing, "
        "timed, in one sitting. They are reusable <b>content</b>.<br>"
        "<b>For a class:</b> create a <b>Sitting</b> of this mock (its own code) — students type that "
        "code on /exam and their results rank within that sitting.<br>"
        "<b>For self-serve platform students:</b> tick <b>Published</b> and they can take it from their "
        "dashboard (first mock free, rest Pro). Students never see a score until you Publish results."
    )
    list_display = ("title", "format_label", "listening_test", "reading_test", "writing_prompt", "published", "is_active", "created_at")
    list_editable = ("published",)
    search_fields = ("title",)
    prepopulated_fields = {"slug": ("title",)}

    @admin.display(description="Format")
    def format_label(self, obj):
        return obj.format_label


@admin.register(Sitting)
class SittingAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Sittings</b> are one supervised administration of a mock to a class. Create one per "
        "class: pick the mock, name it (e.g. 'March morning class'), and set the <b>code</b> the "
        "students type on the /exam page. Each sitting is its own results/ranking bucket, so you can "
        "run the same mock for many classes without their results mixing."
    )
    list_display = ("name", "mock_exam", "code", "is_active", "created_at")
    search_fields = ("name", "code", "mock_exam__title")
    autocomplete_fields = ("mock_exam",)


@admin.register(WritingPrompt)
class WritingPromptAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Writing prompts</b> hold the two tasks a student writes.<br>"
        "<b>To create one:</b> write the Task 1 question (attach a chart / graph / map image if the "
        "task needs one) and the Task 2 essay question. Tick <b>Published</b> to offer it in the "
        "student Writing practice catalogue, or attach it to a <b>Mock exam</b>."
    )
    list_display = ("title", "published", "created_at")
    list_editable = ("published",)


class PracticeDrillForm(forms.ModelForm):
    """Turns the raw include_parts JSON box into tick-to-choose buttons.

    The values are the part/section numbers stored in include_parts. Labels are
    generic here; wk/practice_drill.js relabels them per skill ("Section N" for
    Listening, "Passage N" for Reading) and hides the ones a skill doesn't have
    (Reading has 3, Listening 4). Leaving all unticked means the whole test.
    """

    include_parts = forms.MultipleChoiceField(
        required=False,
        choices=[(str(i), f"Part {i}") for i in range(1, 5)],
        widget=forms.CheckboxSelectMultiple,
        label="Parts to include",
        help_text="Tick the parts to include. Leave all unticked for the whole test.",
    )

    class Meta:
        model = PracticeDrill
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.include_parts:
            self.initial["include_parts"] = [str(int(p)) for p in self.instance.include_parts]

    def clean_include_parts(self):
        return sorted(int(v) for v in (self.cleaned_data.get("include_parts") or []))


@admin.register(PracticeDrill)
class PracticeDrillAdmin(admin.ModelAdmin):
    form = PracticeDrillForm

    class Media:
        js = ("wk/practice_drill.js",)
        css = {"all": ("wk/practice_drill.css",)}

    help_intro = (
        "<b>Practice drills (optional)</b> are a single skill — or even a single part — that a "
        "student practises with <b>instant feedback</b> (unlike a Mock exam, they see their score "
        "right away).<br>"
        "<b>To create one:</b> pick the skill and its test, and optionally list which parts/sections "
        "to include (e.g. <code>[3]</code> for Reading Section 3 only). Then <b>copy the student "
        "link</b> at the top and share it — that's the page they open to sit the drill."
    )
    list_display = ("title", "skill", "is_active", "copy_link", "created_at")
    prepopulated_fields = {"slug": ("title",)}
    readonly_fields = ("student_link",)
    fields = (
        "student_link",
        "title", "slug", "password", "skill",
        "listening_test", "reading_test", "include_parts", "is_active",
    )

    @admin.display(description="Student link")
    def student_link(self, obj):
        """The shareable link + a one-click Copy button, shown on the drill's
        own page so it can be grabbed the moment the drill is saved."""
        if not obj or not obj.pk or not obj.slug:
            return "Save the drill first — its shareable link appears here."
        url = _practice_url(obj.slug)
        return format_html(
            '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
            '<input type="text" readonly value="{0}" onfocus="this.select()" '
            'style="flex:1;min-width:240px;max-width:460px;padding:7px 10px;border-radius:8px;'
            'border:1px solid var(--border-color,#ccc);background:var(--body-bg,#fff);'
            'color:inherit;font:inherit;">'
            '<button type="button" class="wk-primary-action" style="cursor:pointer;white-space:nowrap;" '
            "onclick=\"navigator.clipboard.writeText(this.previousElementSibling.value);"
            "this.textContent='Copied!';setTimeout(()=>this.textContent='Copy link',1500)\">"
            "Copy link</button></div>"
            '<p class="help" style="margin-top:6px;">Share this with students. They enter their '
            "name{1} and sit the drill, then see their score right away.</p>",
            url,
            " and the password" if obj.password else "",
        )

    @admin.display(description="Student link")
    def copy_link(self, obj):
        """A compact Copy button for the changelist, so links can be grabbed
        without opening each drill."""
        if not obj.slug:
            return "—"
        url = _practice_url(obj.slug)
        return format_html(
            '<button type="button" class="button" style="cursor:pointer;" '
            "onclick=\"navigator.clipboard.writeText('{0}');this.textContent='Copied!';"
            "setTimeout(()=>this.textContent='Copy',1500)\">Copy</button>",
            url,
        )


class WritingResultInline(admin.StackedInline):
    """Marking writing from inside the session, so everything for one student is
    on a single page rather than a separate model to hunt down."""

    model = WritingResult
    extra = 0
    can_delete = False
    readonly_fields = (
        "auto_band_display", "ai_assessment", "task1_text", "task2_text",
        "task1_word_count", "task2_word_count", "submitted_at",
    )
    fields = (
        "ai_assessment",
        ("task1_band", "task2_band"),
        ("band_override", "auto_band_display"),
        ("task1_word_count", "task2_word_count"),
        "task1_text",
        "task2_text",
        "submitted_at",
    )
    verbose_name_plural = "Writing — read the two tasks and enter a band for each"

    @admin.display(description="Automatic band (from tasks)")
    def auto_band_display(self, obj):
        """The T1/T2 formula result, shown next to the override box so the
        examiner can see what they'd get automatically before overriding."""
        if obj is None or obj.auto_band is None:
            return "—"
        return bands.fmt(obj.auto_band)

    @admin.display(description="AI assessment (a suggestion — you decide the final band)")
    def ai_assessment(self, obj):
        """The AI's proposed bands + written feedback, shown next to where the
        examiner types the real bands. Never applied automatically."""
        if obj is None or not obj.ai_assessed_at:
            return mark_safe(
                '<span style="color:#8a6d00">Not assessed yet — the AI assessment runs '
                'automatically after submission and appears here shortly. (Re-run in bulk with '
                '<code>manage.py assess_writing</code> if needed.)</span>'
            )
        feedback = escape(obj.ai_feedback or "").replace("\n", "<br>")
        return format_html(
            '<div style="border:1px solid var(--hairline,#e0ddd4);border-radius:10px;padding:12px 14px;'
            'background:var(--wk-accent-sub,#f7efd0);max-width:760px;">'
            '<b>AI suggests</b> — Task 1: <b>{}</b> · Task 2: <b>{}</b>'
            '<div style="margin-top:8px;line-height:1.5;">{}</div>'
            '<div style="margin-top:8px;font-size:12px;opacity:.7;">Self-serve online mocks accept '
            'these automatically. For a supervised sitting, use them to guide the band you enter above, '
            'or the “Accept AI bands” action.</div></div>',
            bands.fmt(obj.ai_task1_band), bands.fmt(obj.ai_task2_band), mark_safe(feedback),
        )


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Exam sessions are where you review results.</b> Each row is one student's attempt, showing "
        "the band for every skill and the overall band.<br>"
        "<b>Listening and Reading</b> are marked automatically — the band comes from the raw score out of "
        "40 (shown in brackets). <b>Writing and Speaking you enter yourself:</b> open a session, read the "
        "two writing tasks and give each a band, and type the speaking band from the interview. The "
        "<b>overall band</b> appears once all four skills are in.<br>"
        "Open a session to see the <b>Answer sheet</b> — every question, what the candidate actually put "
        "and what the key says — which is what you show them if they query a mark. Below it, "
        "<b>Monitoring</b>: how many times they left the test screen during each section, and exactly "
        "when each one was handed in.<br>"
        "Use <b>Download results PDF</b> to get a ranked report for a whole class. "
        "You don't create sessions — they appear as students take exams."
    )
    list_display = (
        "student",
        "status",
        "listening_display",
        "reading_display",
        "writing_display",
        "speaking_band",
        "overall_display",
        "published_display",
        "exits_display",
    )
    # No filter sidebar: the folders (below) already pick the mock test, and it
    # was only crowding the results table. The mock filter still works by URL,
    # which is how the folder links open a test — see lookup_allowed.
    list_filter = ()
    search_fields = ("student__full_name",)
    list_editable = ("speaking_band",)
    # Opening "Exam sessions" shows a folder per mock test (see changelist_view
    # + the custom template); clicking one filters to that test. Within a folder
    # the rows cluster by mock then student name.
    ordering = ("mock_exam", "student__full_name")
    change_list_template = "admin/exams/examsession/change_list.html"

    def lookup_allowed(self, lookup, value, *args, **kwargs):
        # The folder links filter by sitting and/or mock; allow those even though
        # they aren't registered list_filters.
        if lookup in ("sitting__id__exact", "sitting__isnull", "mock_exam__id__exact"):
            return True
        return super().lookup_allowed(lookup, value, *args, **kwargs)

    def changelist_view(self, request, extra_context=None):
        """No sitting selected -> a folder per supervised sitting (a class that
        sat a mock together), plus one self-serve folder PER MOCK for individual
        attempts. Opening a folder ranks just that group — so classes never merge,
        different mocks never merge, and self-serve users never swell a class."""
        extra_context = extra_context or {}
        sitting_id = request.GET.get("sitting__id__exact")
        platform = request.GET.get("sitting__isnull")
        mock_id = request.GET.get("mock_exam__id__exact")
        folder_open = sitting_id is not None or platform is not None
        extra_context["folder_open"] = folder_open
        # This template renders the instruction panel itself, at the very top;
        # tell the shared changelist template not to render it a second time.
        extra_context["suppress_global_help"] = True
        if not folder_open:
            folders = []
            sittings = (
                Sitting.objects.annotate(n_sessions=Count("sessions"))
                .select_related("mock_exam").order_by("-created_at")
            )
            for s in sittings:
                folders.append({
                    "title": s.name, "subtitle": s.mock_exam.title,
                    "count": s.n_sessions, "url": f"?sitting__id__exact={s.pk}",
                })
            # Self-serve attempts, split per mock so each test (and each mini mock)
            # ranks on its own instead of all landing in one lump.
            per_mock = (
                ExamSession.objects.filter(sitting__isnull=True)
                .values("mock_exam").annotate(n=Count("id")).order_by()
            )
            mocks = {
                m.id: m for m in MockExam.objects.filter(
                    id__in=[p["mock_exam"] for p in per_mock])
            }
            for p in sorted(per_mock, key=lambda p: -p["n"]):
                mock = mocks.get(p["mock_exam"])
                if mock is None:
                    continue
                folders.append({
                    "title": mock.title, "subtitle": f"self-serve · {mock.format_label}",
                    "count": p["n"], "url": f"?sitting__isnull=1&mock_exam__id__exact={mock.id}",
                })
            extra_context["session_folders"] = folders
        elif platform is not None:
            qs = ExamSession.objects.filter(sitting__isnull=True)
            if mock_id:
                qs = qs.filter(mock_exam_id=mock_id)
            extra_context["folder_stats"] = self._folder_stats(qs)
        else:
            extra_context["folder_stats"] = self._folder_stats(
                ExamSession.objects.filter(sitting_id=sitting_id))
        return super().changelist_view(request, extra_context=extra_context)

    # Skills in report order; matches ExamSession.bands_by_skill keys.
    SKILL_NAMES = ("Listening", "Reading", "Writing", "Speaking")

    # A writing "attempt" under this many total words isn't a real IELTS essay
    # (the task minimums are 150 + 250 = 400). On self-serve most people type a
    # word or two just to get past the Writing screen and see their L/R result —
    # in the live data genuine essays are 300+ words and the junk is 2–73, with a
    # clean gap between, so 150 cleanly excludes the bypass attempts from the
    # chart and averages without dropping any real (if weak) essay.
    MIN_WRITING_WORDS = 150

    def _stats_by_skill(self, s):
        """Per-skill bands for the report, with non-genuine writing filtered out.
        Same shape as ExamSession.bands_by_skill."""
        by_skill = dict(s.bands_by_skill)
        wr = getattr(s, "writing_result", None)
        if wr is not None and by_skill["Writing"] is not None:
            if (wr.task1_word_count + wr.task2_word_count) < self.MIN_WRITING_WORDS:
                by_skill["Writing"] = None   # not a real attempt — keep it out
        return by_skill

    def _folder_stats(self, sessions_qs):
        """Ranking (best average first) and per-skill band distribution for one
        group of sessions. Sessions with nothing marked (no-shows) and blank/
        near-empty writing are left out so a few drop-outs don't make it messy."""
        sessions = list(
            sessions_qs.select_related(
                "student", "listening_result", "reading_result", "writing_result",
            )
        )
        rows = []
        for s in sessions:
            by_skill = self._stats_by_skill(s)
            present = [b for b in by_skill.values() if b is not None]
            if not present:
                continue   # never really sat it — keep it out of the report
            rows.append({
                "pk": s.pk,
                "name": s.student.full_name,
                "skills": by_skill,
                "avg": sum(present) / len(present),
                "_sort": sum(present) / len(present),
            })
        if not rows:
            return None
        rows.sort(key=lambda r: r["_sort"], reverse=True)

        ranking = []
        for i, r in enumerate(rows, start=1):
            ranking.append({
                "rank": i,
                "pk": r["pk"],
                "name": r["name"],
                "cells": [bands.fmt(r["skills"][name]) for name in self.SKILL_NAMES],
            })

        # One shared band axis so the skill charts line up. Only bands that
        # actually occur, low to high.
        present = sorted({
            b for r in rows for b in r["skills"].values() if b is not None
        })
        axis = [bands.fmt(b) for b in present]

        skills = []
        for name in self.SKILL_NAMES:
            vals = [r["skills"][name] for r in rows if r["skills"][name] is not None]
            n = len(vals)
            counts = {bands.fmt(b): 0 for b in present}
            for v in vals:
                counts[bands.fmt(v)] += 1
            top = max(counts.values()) if counts else 0
            buckets = [
                {
                    "band": label,
                    "count": counts[label],
                    # pct is the true share (the label); h scales the bar to the
                    # tallest bucket so the chart fills its card.
                    "pct": round(100 * counts[label] / n) if n else 0,
                    "h": round(100 * counts[label] / top) if top else 0,
                }
                for label in axis
            ]
            skills.append({
                "name": name,
                "n": n,
                "mean": f"{sum(vals) / n:.1f}" if n else "—",
                "buckets": buckets,
            })

        return {
            "n_students": len(rows),
            "ranking": ranking,
            "skill_labels": self.SKILL_NAMES,
            "axis": axis,
            "skills": skills,
        }
    inlines = [WritingResultInline]
    # AI Writing assessment runs automatically on submission. Self-serve online
    # mocks auto-accept it; for supervised sittings "Accept the AI Writing bands"
    # applies the suggestion — the instructor's call.
    actions = [
        "accept_ai_writing_bands",
        "publish_results", "unpublish_results",
        "download_results_pdf", "download_answer_sheets",
    ]
    readonly_fields = (
        "student", "mock_exam", "started_at", "completed_at",
        "score_summary", "answer_sheet", "monitoring",
    )
    fields = (
        "student", "mock_exam", "status", "speaking_band", "results_published",
        "score_summary", "answer_sheet", "monitoring", "started_at", "completed_at",
    )

    @admin.display(description="Published", boolean=True)
    def published_display(self, obj):
        return obj.results_published

    @admin.action(description="Accept the AI Writing bands (fill Task 1 & 2)")
    def accept_ai_writing_bands(self, request, queryset):
        n = 0
        for session in queryset.select_related("writing_result"):
            writing = getattr(session, "writing_result", None)
            if writing and writing.ai_task1_band is not None:
                writing.task1_band = writing.ai_task1_band
                writing.task2_band = writing.ai_task2_band
                writing.save(update_fields=["task1_band", "task2_band"])
                n += 1
        self.message_user(
            request,
            f"Applied the AI bands to {n} session(s). Review them, then Publish.",
        )

    @admin.action(description="Publish results to the student")
    def publish_results(self, request, queryset):
        from .services import telegram as tg
        sessions = list(queryset.select_related("student", "mock_exam"))
        n = queryset.update(results_published=True)
        # Tell each student on Telegram that their results are ready.
        items = []
        if getattr(settings, "TELEGRAM_BOT_TOKEN", ""):
            base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
            for s in sessions:
                tg_id = getattr(s.student, "telegram_id", None)
                if tg_id:
                    link = f"\nView them: {base}/my/result/{s.id}/" if base else ""
                    items.append((tg_id, f"✅ Your IELTS results for “{s.mock_exam.title}” are ready!{link}"))
            tg.notify_async(items)
        self.message_user(
            request,
            f"Published {n} result(s). Notified {len(items)} student(s) on Telegram.",
        )

    @admin.action(description="Hide results from the student (unpublish)")
    def unpublish_results(self, request, queryset):
        n = queryset.update(results_published=False)
        self.message_user(request, f"Hid {n} result(s) from the student.")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "student", "mock_exam", "listening_result", "reading_result", "writing_result",
            # The answer sheet reads both papers' keys off the mock exam.
            "mock_exam__listening_test", "mock_exam__reading_test",
        )

    @admin.display(description="Listening", ordering="listening_result__score")
    def listening_display(self, obj):
        result = getattr(obj, "listening_result", None)
        if not result:
            return "—"
        return f"{bands.fmt(obj.listening_band)} ({result.score}/40)"

    @admin.display(description="Reading", ordering="reading_result__score")
    def reading_display(self, obj):
        result = getattr(obj, "reading_result", None)
        if not result:
            return "—"
        return f"{bands.fmt(obj.reading_band)} ({result.score}/40)"

    @admin.display(description="Writing")
    def writing_display(self, obj):
        result = getattr(obj, "writing_result", None)
        if not result:
            return "—"
        if result.band is None:
            return "not marked"
        return f"{bands.fmt(result.band)} (T1 {bands.fmt(result.task1_band)} / T2 {bands.fmt(result.task2_band)})"

    @admin.display(description="Overall")
    def overall_display(self, obj):
        overall = obj.overall_band
        return bands.fmt(overall) if overall is not None else "—"

    @admin.display(description="Monitoring")
    def monitoring(self, obj):
        """Per-skill record of how often the candidate left the test screen and
        when each section was handed in — the invigilation trail for a session."""
        rows = []
        for label, attr in (
            ("Listening", "listening_result"),
            ("Reading", "reading_result"),
            ("Writing", "writing_result"),
        ):
            result = getattr(obj, attr, None)
            if not result:
                rows.append((label, "—", "not submitted"))
                continue
            left = result.tab_switches
            left_text = "never left the screen" if left == 0 else (
                "left once" if left == 1 else f"left {left} times"
            )
            submitted = timezone.localtime(result.submitted_at).strftime("%d %b %Y, %H:%M:%S")
            rows.append((label, left_text, submitted))

        flagged = any(
            getattr(obj, a, None) and getattr(obj, a).tab_switches > 0
            for a in ("listening_result", "reading_result", "writing_result")
        )
        head = (
            '<p class="wk-monitor-flag">⚠ This candidate left the test screen during the exam.</p>'
            if flagged else
            '<p class="wk-monitor-ok">✔ No screen exits recorded.</p>'
        )
        body = "".join(
            f"<tr><th>{label}</th><td>{left}</td><td>{when}</td></tr>" for label, left, when in rows
        )
        return format_html(
            '{}<table class="wk-monitor"><tr><th></th><th>Screen exits</th>'
            '<th>Submitted</th></tr>{}</table>',
            mark_safe(head), mark_safe(body),
        )

    @admin.display(description="Answer sheet")
    def answer_sheet(self, obj):
        """Every question, what the candidate put and what the key says.

        This is what settles a complaint: without it the only thing anyone can
        say about a disputed mark is the total. Marks come from the same
        scoring code that produced the score, so the sheet cannot contradict it.
        """
        sections = []
        for label, attr, test_attr in (
            ("Listening", "listening_result", "listening_test"),
            ("Reading", "reading_result", "reading_test"),
        ):
            result = getattr(obj, attr, None)
            if not result:
                continue
            test = getattr(obj.mock_exam, test_attr, None)
            rows = build_answer_sheet(getattr(test, "extracted_data", None), result.answers)
            if not rows:
                continue
            sections.append(self._answer_sheet_table(label, result, rows))
        if not sections:
            return "—"
        return mark_safe("".join(sections))

    @staticmethod
    def _answer_sheet_table(label, result, rows):
        symbols = {"correct": "✔", "partial": "◑", "wrong": "✕", "blank": "–"}
        # Out of what the paper actually asks, not a hardcoded 40 — a practice
        # paper or a single part has fewer.
        total = sum(row["possible"] for row in rows)
        # The rows are marked live; result.score is the number that was worked
        # out at submission time. They disagree when a marking bug has since
        # been fixed — the stored one is what the student was told, so say so
        # here rather than leaving a wrong total sitting next to correct rows.
        awarded = sum(row["awarded"] for row in rows)
        stale = ""
        if awarded != result.score:
            stale = format_html(
                '<p class="wk-as-stale">⚠ The stored score is {} but these answers mark as {}. '
                "It was worked out before a marking fix. Run "
                "<code>python manage.py rescore_results --apply</code> to correct every "
                "stored result.</p>",
                result.score, awarded,
            )
        body = []
        for row in rows:
            given = escape(row["given"]) or '<span class="wk-as-blank">no answer</span>'
            body.append(
                f'<tr class="wk-as-{row["status"]}">'
                f'<td class="wk-as-num">{escape(row["label"])}</td>'
                f'<td class="wk-as-mark">{symbols[row["status"]]}</td>'
                f'<td>{given}</td>'
                f'<td>{escape(row["correct"])}</td>'
                f'<td class="wk-as-pts">{row["awarded"]}/{row["possible"]}</td>'
                "</tr>"
            )
        # Collapsed by default: two 40-question tables would bury the bands and
        # the writing marks that this page is mainly used for.
        flag = " ⚠" if stale else ""
        return (
            f'<details class="wk-answer-sheet"><summary>{escape(label)} — '
            f"{result.score}/{total}{flag} · click to see every answer</summary>"
            f"{stale}"
            '<table class="wk-as-table"><thead><tr>'
            "<th>Q</th><th></th><th>Their answer</th><th>Correct answer</th><th>Mark</th>"
            f"</tr></thead><tbody>{''.join(body)}</tbody></table></details>"
        )

    @admin.display(description="Exits", ordering="listening_result__tab_switches")
    def exits_display(self, obj):
        total = sum(
            getattr(obj, a).tab_switches
            for a in ("listening_result", "reading_result", "writing_result")
            if getattr(obj, a, None)
        )
        return f"⚠ {total}" if total else "0"

    @admin.display(description="Result summary")
    def score_summary(self, obj):
        """The four skills and the overall as a row of band cards — the headline
        read on a session, kept visual rather than a plain table."""
        lr = getattr(obj, "listening_result", None)
        rr = getattr(obj, "reading_result", None)
        wr = getattr(obj, "writing_result", None)
        items = [
            ("Listening", obj.listening_band, f"{lr.score}/40" if lr else None),
            ("Reading", obj.reading_band, f"{rr.score}/40" if rr else None),
            (
                "Writing",
                obj.writing_band,
                f"T1 {bands.fmt(wr.task1_band)} · T2 {bands.fmt(wr.task2_band)}"
                if wr and wr.band is not None else None,
            ),
            ("Speaking", None if obj.speaking_band is None else float(obj.speaking_band), None),
        ]
        chips = []
        for label, band, detail in items:
            val = bands.fmt(band) if band is not None else "—"
            sub = f'<span class="wk-band-sub">{escape(detail)}</span>' if detail else '<span class="wk-band-sub">&nbsp;</span>'
            chips.append(
                f'<div class="wk-band"><span class="wk-band-skill">{label}</span>'
                f'<span class="wk-band-val">{val}</span>{sub}</div>'
            )
        overall = obj.overall_band
        oval = bands.fmt(overall) if overall is not None else "—"
        chips.append(
            '<div class="wk-band wk-band--overall"><span class="wk-band-skill">Overall</span>'
            f'<span class="wk-band-val">{oval}</span>'
            '<span class="wk-band-sub">{}</span></div>'.format(
                "all four skills in" if overall is not None else "awaiting skills"
            )
        )
        return format_html('<div class="wk-bands">{}</div>', mark_safe("".join(chips)))

    @admin.action(description="Download results PDF (ranked)")
    def download_results_pdf(self, request, queryset):
        sessions = queryset.select_related(
            "student", "mock_exam", "listening_result", "reading_result", "writing_result"
        )
        pdf = build_results_pdf(sessions)
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="mock_results.pdf"'
        return response

    @admin.action(description="Download answer sheets (one page per student)")
    def download_answer_sheets(self, request, queryset):
        """The printable version of the answer sheet, for handing to a student
        who queries a mark rather than reading it off a screen."""
        sessions = queryset.select_related(
            "student", "mock_exam", "listening_result", "reading_result",
            "mock_exam__listening_test", "mock_exam__reading_test",
        )
        pdf = build_answer_sheets_pdf(sessions)
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="answer_sheets.pdf"'
        return response


# ---------------------------------------------------------------------------
# Underlying records — written automatically as students take exams. They are
# reviewed in context under Exam sessions, so putting them on the dashboard
# only buries the handful of things an instructor actually acts on.
#
# `get_model_perms` returning {} hides a model from the index and the sidebar
# while leaving its URLs, inlines and admin links fully working — decluttering
# without removing the ability to open a record.
# ---------------------------------------------------------------------------
class AutoRecordAdmin(admin.ModelAdmin):
    """Saved by the app, not created by hand: reachable, but off the dashboard."""

    def get_model_perms(self, request):
        return {}

    def has_add_permission(self, request):
        return False
@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Students &amp; registrations.</b> Anyone who registers for an account lands here as "
        "<b>Pending</b> and cannot log in until you <b>approve</b> them — approve a paid outsider "
        "once you've confirmed their payment (match the phone/Telegram they gave). Names typed to "
        "sit a coded mock also collect here, without an account.<br>"
        "Select rows and use <b>Approve selected accounts</b> to let them in. To grant a student a "
        "mock to sit, add an <b>Enrollment</b>."
    )
    list_display = ("full_name", "contact", "email", "account_status", "pro_display", "full_access_display", "created_at")
    search_fields = ("full_name", "contact", "user__email")
    ordering = ("-created_at",)
    raw_id_fields = ("user",)
    readonly_fields = ("email", "account_status", "created_at")
    fields = ("full_name", "contact", "user", "is_pro", "full_access", "email", "account_status", "created_at")
    actions = ["make_pro", "remove_pro", "grant_full_access", "remove_full_access", "approve_accounts", "suspend_accounts"]

    @admin.display(description="Pro", boolean=True)
    def pro_display(self, obj):
        return obj.is_pro

    @admin.display(description="Full access", boolean=True)
    def full_access_display(self, obj):
        return obj.full_access

    @admin.action(description="Grant FULL access (practice + all mocks)")
    def grant_full_access(self, request, queryset):
        n = queryset.filter(full_access=False).update(full_access=True)
        self.message_user(request, f"Granted full access to {n} student(s) — every practice test and mock unlocked.")

    @admin.action(description="Remove full access")
    def remove_full_access(self, request, queryset):
        n = queryset.filter(full_access=True).update(full_access=False)
        self.message_user(request, f"Removed full access from {n} student(s).")

    @admin.action(description="Mark selected as Pro (after payment)")
    def make_pro(self, request, queryset):
        n = queryset.filter(is_pro=False).update(is_pro=True, pro_since=timezone.now())
        self.message_user(request, f"Upgraded {n} student(s) to Pro — all mocks unlocked for them.")

    @admin.action(description="Remove Pro from selected")
    def remove_pro(self, request, queryset):
        n = queryset.filter(is_pro=True).update(is_pro=False)
        self.message_user(request, f"Removed Pro from {n} student(s).")

    @admin.display(description="Account")
    def account_status(self, obj):
        if not obj.user_id:
            return format_html('<span style="opacity:.55">no account</span>')
        if obj.user.is_active:
            return format_html('<b style="color:#1D6A3A">Approved</b>')
        return format_html('<b style="color:#B45309">Pending</b>')

    @admin.action(description="Approve selected accounts (let them log in)")
    def approve_accounts(self, request, queryset):
        n = 0
        for student in queryset.select_related("user"):
            if student.user_id and not student.user.is_active:
                student.user.is_active = True
                student.user.save(update_fields=["is_active"])
                n += 1
        self.message_user(request, f"Approved {n} account(s) — they can now log in.")

    @admin.action(description="Suspend selected accounts (block login)")
    def suspend_accounts(self, request, queryset):
        n = 0
        for student in queryset.select_related("user"):
            if student.user_id and student.user.is_active:
                student.user.is_active = False
                student.user.save(update_fields=["is_active"])
                n += 1
        self.message_user(request, f"Suspended {n} account(s).")


@admin.register(SpeakingSlot)
class SpeakingSlotAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Speaking slots</b> are the times you're free to examine Speaking. Add a time, the mode "
        "(online/in person), and a meeting link or address. Pro students book them from their page; "
        "you record the band on the <b>Speaking bookings</b>."
    )
    list_display = ("starts_at", "mode", "capacity", "booked_count", "is_active")
    list_filter = ()

    @admin.display(description="Booked")
    def booked_count(self, obj):
        return obj.booked_count


@admin.register(SpeakingBooking)
class SpeakingBookingAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Speaking bookings</b> — a student's reserved time. After the interview, enter their "
        "<b>band</b> (and any feedback); it appears on their Speaking page."
    )
    list_display = ("student", "slot", "band", "created_at")
    list_editable = ("band",)
    autocomplete_fields = ("student",)
    raw_id_fields = ("slot",)

    def save_model(self, request, obj, form, change):
        # Notify the student on Telegram the moment their Speaking band is first
        # recorded (their result appears on the Speaking page).
        was_graded = (
            change and obj.pk
            and SpeakingBooking.objects.filter(pk=obj.pk).values_list("band", flat=True).first() is not None
        )
        super().save_model(request, obj, form, change)
        if obj.band is not None and not was_graded and getattr(settings, "TELEGRAM_BOT_TOKEN", ""):
            from .services import telegram as tg
            tg_id = getattr(obj.student, "telegram_id", None)
            if tg_id:
                base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
                link = f"\nSee it: {base}/my/speaking/" if base else ""
                tg.notify_async([(tg_id, f"🎤 Your Speaking result is ready — Band {obj.band}.{link}")])


class OfflineSpeakingSlotInline(admin.TabularInline):
    model = OfflineSpeakingSlot
    extra = 2


@admin.register(OfflineExam)
class OfflineExamAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>CD Offline sittings</b> — the in-centre exams students book from the CD Offline page. "
        "Set the venue, date, main test time, price and seats; add the <b>Speaking slots</b> below. "
        "See who booked on <b>Offline bookings</b>."
    )
    list_display = ("venue", "date", "start_time", "price", "seats_left", "capacity", "is_active")
    list_editable = ("is_active",)
    list_filter = ("is_active", "date")
    search_fields = ("venue",)
    inlines = (OfflineSpeakingSlotInline,)

    @admin.display(description="Seats left")
    def seats_left(self, obj):
        return obj.seats_left


@admin.register(OfflineBooking)
class OfflineBookingAdmin(admin.ModelAdmin):
    help_intro = "<b>Offline bookings</b> — who reserved which CD Offline sitting (and their Speaking time)."
    list_display = ("student", "exam", "speaking_slot", "created_at")
    autocomplete_fields = ("student",)
    raw_id_fields = ("exam", "speaking_slot")
    list_filter = ("exam__date",)


@admin.register(PaymentRequest)
class PaymentRequestAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Payments</b> — manual, bot-confirmed Pro upgrades. Students pay card-to-card and send a "
        "receipt to the bot; approve it here (or with the buttons in the Telegram chat). Approving a "
        "Pro payment grants the student Pro and notifies them."
    )
    list_display = ("student", "purpose", "amount", "status", "created_at", "decided_at")
    list_filter = ("status", "purpose")
    search_fields = ("student__full_name", "student__contact")
    autocomplete_fields = ("student",)
    raw_id_fields = ("mock_exam", "offline_booking")
    actions = ("approve_payments", "reject_payments")

    @admin.action(description="Approve — grant & notify")
    def approve_payments(self, request, queryset):
        from django.utils import timezone
        n = 0
        for pr in queryset.exclude(status=PaymentRequest.Status.APPROVED).select_related(
                "student", "mock_exam", "offline_booking__exam"):
            pr.status = PaymentRequest.Status.APPROVED
            pr.decided_at = timezone.now()
            pr.save(update_fields=["status", "decided_at"])
            pr.grant()
            if getattr(settings, "TELEGRAM_BOT_TOKEN", "") and pr.student.telegram_id:
                from .services import telegram as tg
                tg.notify_async([(pr.student.telegram_id, pr.student_notice())])
            n += 1
        self.message_user(request, f"Approved {n} payment(s).")

    @admin.action(description="Reject & notify")
    def reject_payments(self, request, queryset):
        from django.utils import timezone
        n = 0
        for pr in queryset.exclude(status=PaymentRequest.Status.REJECTED).select_related("student"):
            pr.status = PaymentRequest.Status.REJECTED
            pr.decided_at = timezone.now()
            pr.save(update_fields=["status", "decided_at"])
            if getattr(settings, "TELEGRAM_BOT_TOKEN", "") and pr.student.telegram_id:
                from .services import telegram as tg
                tg.notify_async([(pr.student.telegram_id, "We couldn't confirm your payment yet. Please re-check and send the receipt again, or message us.")])
            n += 1
        self.message_user(request, f"Rejected {n} payment(s).")


class VoucherRedemptionInline(admin.TabularInline):
    model = VoucherRedemption
    extra = 0
    readonly_fields = ("student", "created_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Voucher)
class VoucherAdmin(admin.ModelAdmin):
    help_intro = (
        "<b>Vouchers</b> — a code your students redeem for <b>full access</b> (unlimited practice and "
        "every mock, free). One code can serve a whole cohort: set <b>Max uses</b> (0 = unlimited) and "
        "an optional expiry. Students redeem it on their dashboard; see who used it below."
    )
    list_display = ("code", "label", "is_active", "used_count", "max_uses", "expires_at")
    list_editable = ("is_active",)
    search_fields = ("code", "label")
    inlines = (VoucherRedemptionInline,)

    @admin.display(description="Used")
    def used_count(self, obj):
        return obj.used_count


# Enrollment has no admin page — Pro (and the first-free rule) is the access
# model now, so manual per-mock grants aren't part of the day-to-day UI.


@admin.register(ListeningResult)
class ListeningResultAdmin(AutoRecordAdmin):
    help_intro = (
        "Listening results are saved automatically when a student submits. Review them in context "
        "under <b>Exam sessions</b>."
    )
    list_display = ("session", "score", "tab_switches", "submitted_at")


@admin.register(ReadingResult)
class ReadingResultAdmin(AutoRecordAdmin):
    help_intro = (
        "Reading results are saved automatically when a student submits. Review them in context "
        "under <b>Exam sessions</b>."
    )
    list_display = ("session", "score", "tab_switches", "submitted_at")


@admin.register(WritingResult)
class WritingResultAdmin(AutoRecordAdmin):
    help_intro = (
        "Writing answers are saved here automatically. There is no auto-grading — open a row to read "
        "the student's Task 1 and Task 2 and give each a band; the combined writing band is worked out "
        "for you (Task 2 counts double).<br>"
        "You can do the same from inside an <b>Exam session</b>, which keeps one student's whole result "
        "on a single page."
    )
    list_display = (
        "session",
        "task1_band",
        "task2_band",
        "writing_band",
        "task1_word_count",
        "task2_word_count",
        "submitted_at",
    )
    list_editable = ("task1_band", "task2_band")

    @admin.display(description="Writing band")
    def writing_band(self, obj):
        return bands.fmt(obj.band)


@admin.register(PracticeAttempt)
class PracticeAttemptAdmin(AutoRecordAdmin):
    help_intro = "Auto-saved record of a completed <b>practice drill</b>."
    list_display = ("drill", "student_name", "score", "total", "submitted_at")


# A single instructor signs in; group-based permissions are noise on the
# dashboard. Users stay registered so staff accounts remain manageable.
admin.site.unregister(Group)
