"""
Single source of truth for the shape of ListeningTest.extracted_data.

Both the extraction prompt (services/extraction/prompt.py) and the
validator (services/validation.py) are built against this schema, so a
change here should be reflected in how you read those two files too.

extracted_data = {
    "parts": [
        {
            "part_number": 1,
            "instructions": "Listen and answer questions 1-10.",
            "blocks": [
                {
                    "type": "note",
                    "instructions": "Complete the notes below. Write ONE WORD...",
                    "title": "Aster cottage",
                    "rows": ["Available for week beginning 1 {{1}}", "Cost: $ {{2}}"]
                },
                {
                    "type": "note",
                    "instructions": "Complete the notes below. Write ONE WORD...",
                    "title": "Perlwinkle Cottage",
                    "rows": ["Part of a building first used as a {{3}}", "..."]
                },
                {
                    "type": "mcq",
                    "instructions": "Choose the correct letter, A, B or C.",
                    "title": "Bridge to Brisbane Fun Run",
                    "questions": [
                        {"num": 11, "text": "...", "options": ["...", "...", "..."]}
                    ]
                },
                {
                    "type": "matching",
                    "instructions": "Label the map below. Write the correct letter, A-I.",
                    "title": "",
                    "pool": ["A", "B", "C"],
                    "image_url": "",
                    "slots": [{"num": 15, "label": "Stage"}]
                }
            ]
        }
    ],
    "answer_key": {"1": "September", "27": "G"}
}

Block types:
- note: note/summary completion. Blanks are written inline in `rows` as
  `{{N}}` tokens where N is the question number, e.g.
  "Cost for the week: $ {{2}}". A part with several named sub-sections
  (e.g. "Aster cottage", then "Perlwinkle Cottage") is modeled as one
  "note" block per sub-section, each with its own `title`, so the
  renderer can print each sub-heading in place. Consecutive note blocks
  that share the same `instructions` text only have it printed once.
  An optional `pool` holds a printed word list ("Complete the notes using
  the list of words, A-I, below"). With a pool the blanks are drop targets
  fed from a visible option box rather than free-text inputs, and the
  answers must be pool entries. `table` takes the same optional `pool`.
- mcq: multiple choice. Each question has its own `options` list;
  answer_key stores the option letter (a, b, c, ...) matching its index.
- matching: a pool of items dragged onto labeled slots. Covers both
  map/plan labeling and "opinions about books" style — same UI either
  way. `image_url` is optional (set only for map-labeling blocks).

`instructions` on a block is optional and only needed when it introduces
a new instruction distinct from the previous block's (a fresh question
type, e.g. switching from note-completion to multiple choice within the
same part). The renderer shows a block's instructions line only when it
differs from the immediately preceding block's — so repeating it on
every block in a same-instruction run (like several note sub-sections)
is harmless but unnecessary.
"""

BLOCK_TYPES = ("note", "mcq", "matching", "table", "multi_mcq")
