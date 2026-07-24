"""
Single source of truth for the shape of ReadingTest.extracted_data.

Reuses the same three question block types as the Listening app (note/mcq/
matching — see listening/services/schema.py for the full rationale), plus
one Reading-specific addition: each section carries its own reading
passage, separate from its question blocks, since the player renders them
in two different panes (passage on the left, questions on the right).

extracted_data = {
    "sections": [
        {
            "section_number": 1,
            "passage_title": "The History of Salt",
            "paragraphs": [
                {"label": "A", "text": "Full paragraph text..."},
                {"label": "B", "text": "Full paragraph text..."}
            ],
            "blocks": [
                {
                    "type": "mcq",
                    "instructions": "Choose the correct letter, A, B, C or D.",
                    "title": "",
                    "questions": [
                        {"num": 1, "text": "...", "options": ["...", "...", "...", "..."]}
                    ]
                },
                {
                    "type": "note",
                    "instructions": "Complete the summary below.",
                    "title": "",
                    "rows": ["Salt was once used as a form of {{5}}"]
                },
                {
                    "type": "matching",
                    "instructions": "Which paragraph contains the following information?",
                    "title": "",
                    "pool": ["A", "B", "C", "D", "E"],
                    "image_url": "",
                    "slots": [{"num": 6, "label": "a description of an early trade route"}]
                }
            ]
        }
    ],
    "answer_key": {"1": "b", "5": "currency", "6": "C"}
}

Block types (identical semantics to Listening):
- note: summary/note completion — blanks are `{{N}}` tokens inline in `rows`.
  An optional `pool` holds a printed word list ("Complete the summary using the
  list of words, A-I, below"). With a pool the blanks are drop targets fed from
  a visible option box rather than free-text inputs, and the answers must be
  pool entries. `table` takes the same optional `pool`, for the same reason.
- mcq: multiple choice. Also used for True/False/Not Given and Yes/No/Not
  Given questions — `options` is just `["True", "False", "Not Given"]` (or
  the Yes/No variant) for those, since structurally they're the same
  three-option single-choice question as a normal MCQ.
- matching: a pool of items matched against labeled slots. Covers
  paragraph-matching ("which paragraph mentions X?" — pool is the
  paragraph letters), heading-matching, and feature/name-matching.

`paragraphs` is the passage itself, independent of the block list. Each
paragraph optionally carries a `label` (A, B, C...) when the passage is
lettered for paragraph-matching questions elsewhere in the section — leave
`label` as "" for passages that aren't lettered.
"""

BLOCK_TYPES = ("note", "mcq", "matching", "table", "multi_mcq")
