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

            # Matching always has a pool; note/table have one only when the
            # paper prints a word list to choose from.
            if block_type == "matching" or (block_type in ("note", "table") and block.get("pool")):
                errors.extend(
                    _validate_pool_answers(part_number, block, answer_key, nums)
                )
            if block_type == "multi_mcq":
                errors.extend(
                    _validate_multi_mcq(part_number, block, answer_key, "Part")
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
    if block_type == "multi_mcq":
        return [n for n in block.get("nums") or [] if isinstance(n, int)]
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


def _validate_pool_answers(part_number, block, answer_key, nums):
    """Answers for a block with an option pool must come from that pool.

    Covers matching blocks and word-bank completion ("complete the notes using
    the list of words A-I below"). In both the candidate drags a pool item in,
    so an answer outside the pool can never be produced — it would mark every
    candidate wrong.
    """
    errors = []
    pool = block.get("pool") or []
    for num in nums:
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


POOLED_BLOCK_TYPES = ("matching", "note", "table")


def canonicalize_matching_answers(data):
    """Turn lettered pool answers into the pool entry they point at.

    Real answer keys report these as the printed letter — "B", "E", "I" —
    because the paper labels the option box A, B, C… Our pool holds the option
    text itself, so a raw letter would fail validation and, worse, score every
    candidate wrong: the student submits the word they dragged, not the letter.

    Applies to any block carrying a pool: matching, and note/table blocks whose
    blanks are filled from a printed word list.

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
            block_type = block.get("type")
            if block_type not in POOLED_BLOCK_TYPES:
                continue
            pool = block.get("pool") or []
            if not pool:
                continue
            for num in _question_numbers_in_block(block_type, block):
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


def _validate_multi_mcq(container_number, block, answer_key, label):
    """Each 'choose TWO/THREE' number needs a key letter that indexes a real
    option, and the correct letters must be distinct — two identical letters
    would silently mean the block only has one right answer."""
    errors = []
    nums = [n for n in block.get("nums") or [] if isinstance(n, int)]
    options = block.get("options") or []
    seen = {}
    for num in nums:
        answer = answer_key.get(str(num))
        if answer is None:
            continue  # missing-key already reported generically
        letter = str(answer).strip().lower()
        index = ord(letter) - ord("a") if len(letter) == 1 and letter.isalpha() else -1
        if not (0 <= index < len(options)):
            errors.append(
                f"{label} {container_number}, question {num}: answer_key value "
                f"'{answer}' is not one of this block's {len(options)} options (A-{chr(ord('A') + len(options) - 1)})."
            )
        elif letter in seen:
            errors.append(
                f"{label} {container_number}, question {num}: answer_key letter '{answer}' "
                f"is repeated (also question {seen[letter]}) — the correct answers must differ."
            )
        else:
            seen[letter] = num
    return errors


def canonicalize_multi_select(data):
    """Merge a split 'choose TWO/THREE' block into one multi_mcq block.

    A choose-N question was extracted as N separate mcq questions that repeat the
    same stem and options — one per mark. Scored as independent single-answer
    questions, order matters: a candidate who picks the right letters in the
    'wrong' slots is marked wrong. Collapsing them into a multi_mcq block (scored
    as a set) fixes that.

    Only a block whose every question shares the identical stem and options is
    converted — that is the unmistakable signature of a choose-N. A normal
    single-answer block has a distinct stem per question and is left alone.

    Returns (data, number_of_blocks_converted).
    """
    converted = 0
    for container in (data.get("parts") or []) + (data.get("sections") or []):
        for block in container.get("blocks") or []:
            if block.get("type") != "mcq":
                continue
            questions = block.get("questions") or []
            if len(questions) < 2:
                continue
            first = questions[0]
            same = all(
                q.get("text") == first.get("text") and q.get("options") == first.get("options")
                for q in questions
            )
            if not same:
                continue
            block["type"] = "multi_mcq"
            block["text"] = first.get("text", "")
            block["options"] = first.get("options") or []
            block["nums"] = [q.get("num") for q in questions if isinstance(q.get("num"), int)]
            block.pop("questions", None)
            converted += 1
    return data, converted
