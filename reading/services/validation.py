"""
Validates extracted_data against reading/services/schema.py before it's
trusted enough to save or generate HTML from. Same checks as
listening/services/validation.py, adapted to sections instead of parts.
"""

import re

from .schema import BLOCK_TYPES

BLANK_TOKEN_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


def validate_extracted_data(data, total_questions):
    errors = []

    if not isinstance(data, dict):
        return ["extracted_data is not a JSON object."]

    sections = data.get("sections")
    answer_key = data.get("answer_key")

    if not isinstance(sections, list) or not sections:
        errors.append("No 'sections' list found (or it's empty).")
        sections = []
    if not isinstance(answer_key, dict):
        errors.append("No 'answer_key' object found.")
        answer_key = {}

    question_locations = {}

    for section in sections:
        section_number = section.get("section_number", "?")
        blocks = section.get("blocks") or []
        for block_index, block in enumerate(blocks):
            block_type = block.get("type")
            if block_type not in BLOCK_TYPES:
                errors.append(
                    f"Section {section_number}, block {block_index}: unknown type "
                    f"'{block_type}' (expected one of {BLOCK_TYPES})."
                )
                continue

            nums = _question_numbers_in_block(block_type, block)
            for num in nums:
                question_locations.setdefault(num, []).append(f"section {section_number}")

            if block_type == "matching":
                errors.extend(_validate_matching_answers(section_number, block, answer_key))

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


def _validate_matching_answers(section_number, block, answer_key):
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
                f"Section {section_number}, question {num}: answer_key value "
                f"'{answer}' is not one of this block's pool values {pool}."
            )
    return errors
