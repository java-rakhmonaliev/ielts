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
   WORD LIST: when the paper prints a box of lettered options to choose from
   ("Complete the summary using the list of words, **A-I**, below"), the blanks
   are NOT free typing — the candidate picks from that box. Put every option
   from the box into a `pool` array on the block, in the printed order (A first),
   text only, without the letters. Never drop the box: without it a candidate
   cannot answer at all. A completion block with no printed option box has no
   `pool` key.
   SHORT-ANSWER QUESTIONS: when the instructions say "Answer the questions below"
   and each row is a full question rather than a sentence with a gap, still use
   the "note" type and append {{{{N}}}} at the very end of that row to mark the
   answer slot, e.g. "**11** In which year did farmers stop using chemicals? {{{{11}}}}"
   Never omit {{{{N}}}} — without it the question is invisible to the validator.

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

4. "table" — a grid: the paper prints a real table with column headers and rows,
   and the blanks sit inside its cells. Use this whenever the layout is a grid
   rather than a running list of lines — timetables, price lists, comparison
   charts, "complete the table below". Do NOT flatten a table into "note" rows:
   the column a blank sits in is part of the question, and a candidate who can't
   see the grid can't answer it.
   `headers` holds the column headings in order, left to right (use an empty
   string for a blank corner cell). `rows` is a list of rows, each a list of
   cells in the same column order — so every row must have the same number of
   cells as `headers`. A cell is plain text, and carries a {{{{N}}}} token for
   each blank in it. A cell may be empty (""). If the table has a stub/row-label
   column, it is simply the first column.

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
        {{"type": "multi_mcq", "instructions": "Choose TWO letters, A-E.", "title": "<or empty string>",
         "text": "<the single question stem>", "options": ["<option A>", "<option B>", "..."],
         "nums": [11, 12]}},
        {{"type": "mcq", "instructions": "<or empty string>", "title": "<or empty string>",
         "questions": [{{"num": 1, "text": "<question stem or statement>", "options": ["...", "...", "..."]}}]}},
        {{"type": "note", "instructions": "<or empty string>", "title": "<or empty string>",
         "rows": ["<line with a {{{{N}}}} token for every blank in it>", "..."],
         "pool": ["<only when the paper prints a box of options to choose from>"]}},
        {{"type": "table", "instructions": "<or empty string>", "title": "<table heading or empty string>",
         "headers": ["<column 1>", "<column 2>", "..."],
         "rows": [["<cell>", "<cell with a {{{{N}}}} token>"], ["...", "..."]],
         "pool": ["<only when the paper prints a box of options to choose from>"]}},
        {{"type": "matching", "instructions": "<or empty string>", "title": "<or empty string>",
         "pool": ["...", "..."], "image_url": "",
         "slots": [{{"num": 6, "label": "<the statement/feature being matched>"}}]}}
      ]
    }}
  ],
  "answer_key": {{"1": "<answer exactly as the key prints it, keeping any / OR ( ) alternatives>", "2": "..."}}
}}

Rules that matter:
- Every question from 1 to {total_questions} must appear in exactly one block, and every
  one of those must have a matching "answer_key" entry, using the question number
  as a string key.
- For "mcq" answers, store the option letter (a, b, c, ...) as printed in reading
  order — lowercase, matching the option's zero-based position (a = first option).
- CHOOSE TWO / THREE: when one question tells the candidate to pick more than one
  letter ("Choose TWO letters", "Which THREE ..."), emit a SINGLE "multi_mcq"
  block — never one "mcq" question per mark, and never repeat the stem. Put the
  shared stem in `text`, the shared options in `options`, and every question
  number the instruction covers in `nums`. Give one answer_key entry per number,
  each a distinct correct letter.
- For any block with a `pool` ("matching", or a completion block with a word
  list), prefer the option text copied verbatim from that block's own `pool`
  (same casing, same punctuation) — never a paraphrase, and never text belonging
  to a different block's pool. If the answer key prints only the option letter
  (A, B, C…) or a Roman numeral (i, ii, iii, iv…), give that as-is: it is read
  as an index into this block's pool, so it must match the order the options are
  printed in.
- MULTIPLE ACCEPTED ANSWERS: real keys often allow more than one spelling
  ("September/Sept", "colour OR color") or mark words optional ("(the) library").
  Preserve that exactly as printed — keep the "/", the " OR ", and the brackets.
  Do NOT flatten it to a single answer, and do NOT invent alternatives that the
  key does not give. Where the key lists genuinely distinct answers for one
  number, you may instead use a JSON array: {{"7": ["book", "books"]}}.
- FORMATTING FIDELITY: reproduce the paper's own wording and emphasis.
  * Keep every heading and sub-heading in `title`, worded exactly as printed
    (including any capitalisation the paper uses, e.g. "TRANSPORT SURVEY").
  * Keep `instructions` verbatim, including the word-limit line
    ("Write ONE WORD AND/OR A NUMBER for each answer.").
  * Where the paper prints text in **bold** or *italic* for emphasis — most often
    the word limit, a key term, or a column header — mark it up inline with
    Markdown: `**bold**` and `*italic*`. Use this inside `rows`, `title`,
    `instructions`, question `text` and `options`. Use it only where the paper
    really emphasises something; do not decorate ordinary text.
  * Keep the paper's own line breaks in `rows`: one printed line per array entry.
  * BULLETS: where the paper prints a bulleted or dashed list, start that row
    with "- " (a hyphen and a space). Keep one bullet per row. Use this only for
    lines the paper actually bullets — running prose stays unbulleted.
  * TABLES: if the paper prints a grid, emit a "table" block — never a "note"
    block with the columns run together. Keep the column headings exactly as
    printed, keep every row the same length as `headers`, and put each blank in
    the cell it actually occupies.
- Pull the answer key from wherever it appears in the PDF (often a separate answer
  sheet at the end) in this same pass — do not ask for it separately. If a separate
  answer-key document is supplied after the paper, that key is authoritative.
- If the PDF is a scanned image, still read it visually — do not give up.
- Output only the raw JSON object above. No markdown code fences, no ```json,
  no preamble, no trailing commentary — the response body must be valid JSON on
  its own, starting with {{ and ending with }}.
"""