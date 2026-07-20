"""
The system prompt sent to whichever AI provider is doing the extraction.
Both reading/services/extraction/gemini_extractor.py and claude_extractor.py
send exactly this string. Keep this in sync with reading/services/schema.py.
"""


def build_extraction_prompt(total_questions: int) -> str:
    return f"""You are extracting a real IELTS Reading test from a PDF into strict JSON.

The PDF contains {total_questions} questions split across 3 reading passages (sections).
Each section has a passage and one or more question "blocks", each exactly one of
these three types:

1. "note" — summary/note/table completion. Represent each blank inline in the row
   text as a `{{{{N}}}}` token, where N is the question number, e.g.
   "Salt was once used as a form of {{{{5}}}}". Keep the surrounding wording exactly
   as printed.

2. "mcq" — multiple choice, including True/False/Not Given and Yes/No/Not Given
   questions (model these as an "mcq" question whose `options` array is exactly
   `["True", "False", "Not Given"]` or `["Yes", "No", "Not Given"]`, in that order —
   they're structurally a 3-option multiple choice question). For ordinary lettered
   multiple choice, `options` is the option text in reading order (do not include
   the letters themselves — the letter is just the option's position).

3. "matching" — a pool of items matched against labeled slots. Covers paragraph
   matching ("Which paragraph contains the following information?" — `pool` is the
   passage's own paragraph letters), matching headings to paragraphs, and matching
   features/names/dates to statements. `pool` holds the literal draggable items in
   the order printed; `slots` holds the fixed prompts being matched against, each
   with its question number.

Every block may carry an optional `"instructions"` string — the specific
instruction line printed for that block. Set it whenever a block introduces a new
instruction different from the block before it in the same section; if two blocks
in a row share the same instruction, only the first needs it set.

Separately from the blocks, extract the passage itself into `paragraphs`: one
entry per paragraph, each with its literal text. If the passage's paragraphs are
labeled (A, B, C...) — common when a paragraph-matching or heading-matching
question refers to them by letter — set each paragraph's `label` to that letter;
otherwise leave `label` as "".

Output this exact JSON shape and nothing else:

{{
  "sections": [
    {{
      "section_number": 1,
      "passage_title": "<the passage's own title as printed>",
      "paragraphs": [
        {{"label": "<letter or empty string>", "text": "<full paragraph text, verbatim>"}}
      ],
      "blocks": [
        {{"type": "mcq", "instructions": "<or empty string>", "title": "<or empty string>",
         "questions": [{{"num": 1, "text": "<question stem or statement>", "options": ["...", "...", "..."]}}]}},
        {{"type": "note", "instructions": "<or empty string>", "title": "<or empty string>",
         "rows": ["<line with a {{{{N}}}} token for every blank in it>", "..."]}},
        {{"type": "matching", "instructions": "<or empty string>", "title": "<or empty string>",
         "pool": ["...", "..."], "image_url": "",
         "slots": [{{"num": 6, "label": "<the statement/feature being matched>"}}]}}
      ]
    }}
  ],
  "answer_key": {{"1": "<answer text or option letter>", "2": "..."}}
}}

Rules that matter:
- Every question from 1 to {total_questions} must appear in exactly one block, and every
  one of those must have a matching "answer_key" entry, using the question number
  as a string key.
- For "mcq" answers (including True/False/Not Given), store the option letter
  (a, b, c, ...) matching the option's zero-based position in its own `options`
  array — lowercase.
- For "matching" answers, the value MUST be exactly one of that block's own `pool`
  entries, copied verbatim (same casing, same punctuation) — never a paraphrase and
  never a letter/word that belongs to a different block's pool.
- Pull the answer key from wherever it appears in the PDF (often a separate answer
  sheet at the end) in this same pass — do not ask for it separately.
- Extract the full passage text for every section — the reader needs to actually
  read it, not a summary of it.
- If the PDF is a scanned image, still read it visually — do not give up.
- Output only the raw JSON object above. No markdown code fences, no ```json,
  no preamble, no trailing commentary — the response body must be valid JSON on
  its own, starting with {{ and ending with }}.
"""
