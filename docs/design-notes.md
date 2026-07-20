# IELTS Listening Test Generator — Design Notes

## Goal
One private Django admin page: upload a listening test PDF → it gets parsed automatically → click "Generate" → get the same kind of self-contained HTML test file we reverse-engineered (screens, audio gate, drag/blank/MCQ questions, auto-scoring), with almost no manual retyping of questions.

## The three question types (this is the whole engine)
Every part of a real IELTS listening test is one of:
- **note** — note/summary completion (blanks in text)
- **mcq** — multiple choice
- **matching** — a pool of items dragged onto labeled slots (this covers both map-labeling and the book-opinions style, they're the same UI)

One generic renderer per type replaces the four hand-written `renderPart1..4()` functions from the reference file.

## Data model (lean version)

```python
class ListeningTest(models.Model):
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    password = models.CharField(max_length=100)
    audio_url = models.URLField()
    raw_pdf = models.FileField(upload_to="listening_pdfs/")
    extracted_data = models.JSONField(blank=True, null=True)  # parts + blocks + answer_key
    created_at = models.DateTimeField(auto_now_add=True)
```

`extracted_data` is a single JSON blob — one source of truth for the whole test:

```json
{
  "parts": [
    {
      "part_number": 1,
      "instructions": "Complete the notes below. Write ONE WORD...",
      "blocks": [
        {"type": "note", "title": "Aster cottage",
         "rows": ["Available for week beginning 1 {{1}}", "Cost for the week: $ {{2}}"]},
        {"type": "mcq", "title": "...", "questions": [
          {"num": 11, "text": "...", "options": ["...", "...", "..."]}
        ]},
        {"type": "matching", "pool": ["A","B","C"], "image_url": "https://...",
         "slots": [{"num": 15, "label": "Stage"}]}
      ]
    }
  ],
  "answer_key": {"1": "September", "27": "G"}
}
```

Starting with one flat JSONField (instead of normalized `TestPart`/`QuestionBlock` tables) means the AI extraction step below can write straight into one field with no ORM mapping code. Normalize later only if hand-fixing individual questions in the admin UI turns out to be common enough to be worth it.

## Extraction pipeline (PDF → structured JSON) — the automatic part

1. Upload the PDF via the Django admin (`raw_pdf` field).
2. An admin action, "Extract with AI," sends the **PDF file itself** (not pre-extracted text) to the Anthropic API as a document input, along with a system prompt that:
   - spells out the exact JSON schema above
   - tells it how to recognize each block type ("Questions 1–10, complete the notes" → `note`; lettered options → `mcq`; a boxed list of items to drag → `matching`)
   - tells it to pull the answer key section too, in the **same pass**, and constrains each matching-type answer to be one of that block's literal pool values (this is what stops the Part 3 letter/sentence mismatch bug we found earlier from ever getting generated)
   - says: output only JSON, no markdown fences, no preamble
   - a model like `claude-sonnet-5` is a reasonable choice here — strong document/layout understanding, and this only needs to run once per test
3. Parse the response (strip any stray ```` ```json ```` fences defensively), then run a validation pass before saving:
   - every question 1–40 appears in exactly one block
   - every question 1–40 has an `answer_key` entry
   - every matching-block answer is actually a member of that block's `pool`
4. Save to `extracted_data`. Surface any validation failures in the admin so you fix just the one broken block instead of re-uploading the whole PDF.

**Why not just extract raw text (pdfplumber/PyMuPDF) and regex it?** Raw text extraction throws away layout — it can't tell "these six lines in a box" mean "matching pool" versus "this is a paragraph," and every test-writer formats their PDF slightly differently. Sending the PDF to an LLM that's seen the IELTS format directly reconstructs that structure instead of you writing brittle per-template parsing code. It also handles scanned/image PDFs, which plain text extraction can't.

## Generation pipeline (JSON → HTML)

Admin action "Generate HTML": take `extracted_data`, run it through the generic 3-type template engine (the state machine, audio gate, drag-drop, contrast/text-size, scoring, and band table are copied almost unchanged from the reference file — none of that logic is test-specific), embed the JSON as `TEST_DATA` in a `<script>` tag, return the finished file as a download.

## Media links

Map images and audio stay plain `URLField`s you fill in yourself (ImgBB/Catbox/R2 — see earlier notes). A PDF has no way to tell the system "here's the map" as a linkable asset, so this one part stays manual.

## Next step

Scaffold `models.py`, `admin.py`, the extraction view, and the generic 3-type render engine, whenever you're ready to start.

---

## Implementation changelog (what changed while building this)

- **Provider abstraction, Gemini active first.** `listening/services/extraction/` has a `BaseExtractor` interface with two implementations — `GeminiExtractor` and `ClaudeExtractor` — picked at runtime by `AI_PROVIDER` in `.env`. Both send the raw PDF bytes directly (Gemini via `types.Part.from_bytes`, Claude via a base64 `document` content block), same as the design called for. Currently `AI_PROVIDER=gemini` for testing; flipping it to `claude` (plus an `ANTHROPIC_API_KEY`) is the only change needed to switch.
- **Block-level `instructions`, added to the schema.** The original schema had one `instructions` string per *part*. Real tests need more granularity than that — Part 2 in the reference file has "Choose the correct letter, A, B or C." for Q11–14 and then a completely different "Label the map below" instruction for Q15–20, both inside the same part. Each block now carries an optional `instructions` field; the renderer only prints it when it differs from the previous block's, so a run of same-instruction blocks (see next point) doesn't repeat itself.
- **One `note` block per named sub-section.** Part 1 and Part 4 in the reference file both have several named sub-headings inside one instruction group (Aster cottage → Perlwinkle Cottage → The town → Payment). Modeled as one `note` block per sub-heading, each with its own `title`, rather than trying to cram multiple headings into a single block's flat `rows` list.
- **Validation runs automatically after every extraction**, not as a separate step — `listening/services/validation.py` implements exactly the three checks listed above, plus a duplicate-question check, and results are shown directly on the admin change form instead of just blocking a save.

## Round 2 — bug fixes, flexible audio, S3-ready storage, admin redesign, Reading

- **Highlighting bug fixed.** `content-area`'s innerHTML is fully replaced on every part/section navigation, which was wiping out `<mark>` highlight elements. A highlight is now recorded as "the Nth occurrence of this exact string in this part," and `reapplyHighlights()` re-wraps the same occurrences every time a part renders — highlights now survive navigating away and back.
- **Fullscreen removed entirely.** The player used to call `requestFullscreen()` right after the ID screen. That API is unreliable inside embedded/in-app browsers (Telegram's WebView especially) and its own transition can fire spurious focus/visibility events — which was auto-submitting the test before the student ever saw a question. It's gone; auto-submit-on-tab-switch now only listens for `visibilitychange` and arms on a 2-second delay after the test screen appears, so no startup-adjacent event can trigger it early.
- **Flexible audio.** `audio_url` is gone. `ListeningTest` now has `audio_mode` (single file for the whole test, or one file per part) plus the matching `FileField`s, validated in `clean()`. The generated player's `handleAudioForPart()` gates each part's audio independently in per-part mode, or gates once and plays continuously in the background in single mode — matching how real tests are actually recorded and distributed.
- **S3-ready storage.** `USE_S3` in `.env` switches `STORAGES["default"]` between local disk and `storages.backends.s3.S3Storage` (django-storages) — no code changes, same pattern as `AI_PROVIDER`. Sits on local disk in dev; flip the flag and fill in `AWS_*` when deploying.
- **Admin redesign.** Reskinned via Django's own admin CSS custom properties (`static/listening/admin.css`) rather than fighting individual selectors — paper/ink palette, monospace for status/data, a bordered status stamp, ledger-style changelist table, refined JSON preview panel. Same stylesheet is shared by both apps.
- **New: Reading test generator.** `reading/` mirrors `listening/`'s architecture — same AI provider abstraction, same note/mcq/matching block engine (True/False/Not Given modeled as a 3-option `mcq`), same validation pattern. Differences: `sections` (3) instead of `parts` (4), each section carries its own passage (`paragraphs`, optionally lettered) rendered in a separate pane from its questions; no audio at all; a configurable countdown timer (`duration_minutes`, default 60) auto-submits at zero; no fullscreen from the start, learning from the Listening bug above.
