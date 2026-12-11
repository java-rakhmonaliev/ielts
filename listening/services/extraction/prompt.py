"""
The system prompt sent to whichever AI provider is doing the extraction.
Both listening/services/extraction/gemini_extractor.py and
claude_extractor.py send exactly this string, so a prompt fix only has to
happen in one place. Keep this in sync with listening/services/schema.py.
"""


def build_extraction_prompt(total_questions: int, exam_type: str = "ielts") -> str:
    if exam_type == "cefr":
        intro = (
            "You are extracting a real Uzbekistan National CEFR Multi-level Listening test from a PDF into strict JSON.\n\n"
            f"The PDF contains {total_questions} questions split across 6 parts. Every part is made"
        )
    else:
        intro = (
            "You are extracting a real IELTS Listening test from a PDF into strict JSON.\n\n"
            f"The PDF contains {total_questions} questions split across 4 parts. Every part is made"
        )
    return f"""{intro}
of one or more "blocks", and every block is exactly one of these three types:

1. "note" — note/summary completion (blanks inside a paragraph or list of lines).
   Recognize it from instructions like "Complete the notes/summary/table below" or
   "Write ONE WORD AND/OR A NUMBER for each answer". Represent each blank inline in
   the row text as a `{{{{N}}}}` token, where N is the question number, e.g.
   "Cost for the week: $ {{{{2}}}}". Keep the surrounding wording exactly as printed.
   If the notes have named sub-sections (e.g. "Aster cottage", then later
   "Perlwinkle Cottage"), output ONE "note" block PER sub-section, each with its own
   `title` set to that sub-section's heading and only the rows under it — do not
   merge multiple sub-sections into one block.
   WORD LIST: when the paper prints a box of lettered options to choose from
   ("Complete the notes using the list of words, **A-I**, below"), the blanks are
   NOT free typing — the candidate picks from that box. Put every option from the
   box into a `pool` array on the block, in the printed order (A first), text
   only, without the letters. Never drop the box: without it a candidate cannot
   answer at all. A completion block with no printed option box has no `pool` key.

2. "mcq" — multiple choice. Recognize it from lettered options (A, B, C) under a
   question stem, with instructions like "Choose the correct letter, A, B or C." Each
   question gets its own `options` array in reading order (do not include the letters
   in the option text itself — the letter is just the option's position).

3. "matching" — a pool of items dragged onto labeled slots. This covers BOTH
   map/plan/diagram labeling (drag a letter onto a labeled feature) and
   "match this opinion/description to that item" questions (drag a phrase onto an
   item name) — they are the same block type. Recognize it from instructions like
   "Label the map/plan below" or "What is said about X? Choose your answers from the
   box". `pool` holds the literal draggable items (letters or phrases, in the order
   printed in the box). `slots` holds the fixed labels being matched against, each
   with its question number. Set `image_url` to "" unless the PDF itself embeds a
   directly usable image URL (it usually doesn't — leave it blank, a human will add
   the map image link separately).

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
instruction line printed for that block (e.g. "Choose the correct letter, A, B or
C." or "Label the map below."). Set it whenever a block introduces a *new*
instruction different from the block before it (a new question type, or a new
"choose N answers from the box" rule). For a run of several "note" sub-section
blocks that all follow the same single instruction line, put that instruction on
the first block of the run only — repeating it on every block in the run is fine
but unnecessary.

Output this exact JSON shape and nothing else:

{{
  "parts": [
    {{
      "part_number": 1,
      "instructions": "<one short line, e.g. 'Listen and answer questions 1-10.'>",
      "blocks": [
        {{"type": "note", "instructions": "<or empty string>", "title": "<sub-section heading or empty string>",
         "rows": ["<line with a {{{{N}}}} token for every blank in it>", "..."],
         "pool": ["<only when the paper prints a box of options to choose from>"]}},
        {{"type": "multi_mcq", "instructions": "Choose TWO letters, A-E.", "title": "<heading or empty string>",
         "text": "<the single question stem>", "options": ["<option A>", "<option B>", "..."],
         "nums": [11, 12]}},
        {{"type": "mcq", "instructions": "<or empty string>", "title": "<section heading or empty string>",
         "questions": [{{"num": 11, "text": "<question stem>", "options": ["...", "...", "..."]}}]}},
        {{"type": "table", "instructions": "<or empty string>", "title": "<table heading or empty string>",
         "headers": ["<column 1>", "<column 2>", "..."],
         "rows": [["<cell>", "<cell with a {{{{N}}}} token>"], ["...", "..."]],
         "pool": ["<only when the paper prints a box of options to choose from>"]}},
        {{"type": "matching", "instructions": "<or empty string>", "title": "<section heading or empty string>",
         "pool": ["...", "..."], "image_url": "",
         "slots": [{{"num": 15, "label": "<the fixed label being matched>"}}]}}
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
  number the instruction covers in `nums` (e.g. [11, 12] for "Questions 11 and
  12"). Give one answer_key entry per number, each a distinct correct letter.
- For any block with a `pool` ("matching", or a completion block with a word
  list), prefer the option text copied verbatim from that block's own `pool`
  (same casing, same punctuation) — never a paraphrase, and never text belonging
  to a different block's pool. If the answer key prints only the option letter
  (A, B, C…), give that letter: it is read as an index into this block's pool,
  so it must match the order the options are printed in.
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
