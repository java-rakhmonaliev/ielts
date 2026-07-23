"""
Validates extracted_data against listening/services/schema.py before it's
trusted enough to save or generate HTML from.

Checks (per the design notes):
  1. every question 1..N appears in exactly one block
  2. every question has an answer_key entry
  3. every matching-block answer is actually a member of that block's pool

Returns a flat list of human-readable error strings. An empty list means
the data is valid. Errors point at a specific question/block wherever
possible so a broken part can be fixed by hand without re-uploading the
whole PDF.
"""

import re

from .schema import BLOCK_TYPES

BLANK_TOKEN_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


def validate_extracted_data(data, total_questions):
    errors = []

    if not isinstance(data, dict):
        return ["extracted_data is not a JSON object."]

    parts = data.get("parts")
    answer_key = data.get("answer_key")

    if not isinstance(parts, list) or not parts:
        errors.append("No 'parts' list found (or it's empty).")
        parts = []
    if not isinstance(answer_key, dict):
        errors.append("No 'answer_key' object found.")
        answer_key = {}

    # question_locations: question number -> list of (part_number, block_index)
    # it appeared in. Used to catch both "missing" and "appears twice".
    question_locations = {}

    for part in parts:
        part_number = part.get("part_number", "?")
        blocks = part.get("blocks") or []
        for block_index, block in enumerate(blocks):
            block_type = block.get("type")
            if block_type not in BLOCK_TYPES:
                errors.append(
                    f"Part {part_number}, block {block_index}: unknown type "
                    f"'{block_type}' (expected one of {BLOCK_TYPES})."
                )
                continue

            nums = _question_numbers_in_block(block_type, block)
            for num in nums:
                question_locations.setdefault(num, []).append(
                    f"part {part_number}"
                )

            if block_type == "matching":
                errors.extend(
                    _validate_matching_answers(part_number, block, answer_key)
                )

    for num, locations in question_locations.items():
        if len(locations) > 1:
            errors.append(
                f"Question {num} appears in more than one block: {', '.join(locations)}."
            )

    expected = set(range(1, total_questions + 1))
    found = set(question_locations.keys())

    missing = sorted(expected - found)
    if missing:
        errors.append(f"Questions missing from all blocks: {missing}.")

    unexpected = sorted(found - expected)
    if unexpected:
        errors.append(
            f"Questions found outside the expected 1–{total_questions} range: {unexpected}."
        )

    for num in sorted(expected):
        if str(num) not in answer_key:
            errors.append(f"Question {num} has no answer_key entry.")

    return errors


def _question_numbers_in_block(block_type, block):
    if block_type == "note":
        nums = []
        for row in block.get("rows") or []:
            nums.extend(int(m) for m in BLANK_TOKEN_RE.findall(row))
        return nums
    if block_type == "mcq":
        return [q.get("num") for q in block.get("questions") or [] if "num" in q]
    if block_type == "matching":
        return [s.get("num") for s in block.get("slots") or [] if "num" in s]
    if block_type == "table":
        # Blanks live in the cells; headers are labels only and never numbered.
        nums = []
        for row in block.get("rows") or []:
            for cell in row or []:
                nums.extend(int(m) for m in BLANK_TOKEN_RE.findall(str(cell)))
        return nums
    return []


def _validate_matching_answers(part_number, block, answer_key):
    errors = []
    pool = block.get("pool") or []
    for slot in block.get("slots") or []:
        num = slot.get("num")
        if num is None:
            continue
        answer = answer_key.get(str(num))
        if answer is None:
            continue  # already reported as a missing answer_key entry
        if answer not in pool:
            errors.append(
                f"Part {part_number}, question {num}: answer_key value "
                f"'{answer}' is not one of this block's pool values {pool}."
            )
    return errors

def canonicalize_matching_answers(data):
    """Turn lettered matching answers into the pool entry they point at.

    Real answer keys report matching questions as the printed letter — "B", "E",
    "I" — because the paper labels the option box A, B, C… Our pool holds the
    option text itself, so a raw letter would fail validation and, worse, score
    every candidate wrong: the student submits the sentence they dragged, not
    the letter.

    A letter is only treated as an index when it isn't already a valid pool
    value, so map-labelling blocks whose options genuinely are "A"/"B"/"C" are
    left untouched.

    Returns (data, number_of_answers_rewritten).
    """
    answer_key = (data or {}).get("answer_key")
    if not isinstance(answer_key, dict):
        return data, 0

    fixed = 0
    for container in (data.get("parts") or []) + (data.get("sections") or []):
        for block in container.get("blocks") or []:
            if block.get("type") != "matching":
                continue
            pool = block.get("pool") or []
            if not pool:
                continue
            for slot in block.get("slots") or []:
                num = slot.get("num")
                if num is None:
                    continue
                key = str(num)
                answer = answer_key.get(key)
                if not isinstance(answer, str) or answer in pool:
                    continue
                letter = answer.strip()
                if len(letter) != 1 or not letter.isalpha():
                    continue
                index = ord(letter.upper()) - ord("A")
                if 0 <= index < len(pool):
                    answer_key[key] = pool[index]
                    fixed += 1
    return data, fixed
