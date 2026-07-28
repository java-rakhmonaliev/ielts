"""
Validates extracted_data against reading/services/schema.py before it's
trusted enough to save or generate HTML from. Same checks as
listening/services/validation.py, adapted to sections instead of parts.
"""

import re

from .schema import BLOCK_TYPES

BLANK_TOKEN_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")
_PREFIX_RE = re.compile(r"^\*{0,2}(\d+)\*{0,2}[\s.]")

_ROMAN = {
    'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5,
    'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9,
    'x': 10, 'xi': 11, 'xii': 12,
}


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

            # Matching always has a pool; note/table have one only when the
            # paper prints a word list to choose from.
            if block_type == "matching" or (block_type in ("note", "table") and block.get("pool")):
                errors.extend(_validate_pool_answers(section_number, block, answer_key, nums))
            if block_type == "multi_mcq":
                errors.extend(
                    _validate_multi_mcq(section_number, block, answer_key, "Section")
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
            found = BLANK_TOKEN_RE.findall(row)
            if found:
                nums.extend(int(m) for m in found)
            else:
                # fallback: "**11** question text" with no {{}} token
                m = _PREFIX_RE.match(str(row).strip())
                if m:
                    nums.append(int(m.group(1)))
        return nums
    if block_type == "mcq":
        return [q.get("num") for q in block.get("questions") or [] if "num" in q]
    if block_type == "multi_mcq":
        return [n for n in block.get("nums") or [] if isinstance(n, int)]
    if block_type == "matching":
        return [s.get("num") for s in block.get("slots") or [] if "num" in s]
    if block_type == "table":
        nums = []
        for row in block.get("rows") or []:
            for cell in row or []:
                nums.extend(int(m) for m in BLANK_TOKEN_RE.findall(str(cell)))
        return nums
    return []


def _validate_pool_answers(section_number, block, answer_key, nums):
    """Answers for a block with an option pool must come from that pool.

    Covers matching blocks and word-bank completion ("complete the summary
    using the list of words A-I below"). In both the candidate drags a pool
    item in, so an answer outside the pool can never be produced — it would
    mark every candidate wrong.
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
                f"Section {section_number}, question {num}: answer_key value "
                f"'{answer}' is not one of this block's pool values {pool}."
            )
    return errors


POOLED_BLOCK_TYPES = ("matching", "note", "table")

# A printed IELTS gap: a (often bold) question number butted against a run of
# leader dots / an underline, e.g. "larger **6** ……………", "being 11 ____".
# The leader is what disambiguates it from an ordinary number in the prose
# ("in 1855", "150 studies", "-18 degrees"), so we require one.
_LEADER = r"(?:[…⋯·․‥]+|_{2,}|\.{4,}|(?:\.[ \t]){2,}\.?)"
_INLINE_BLANK_RE = re.compile(r"\*{0,2}(\d{1,3})\*{0,2}[ \t]*" + _LEADER)


def _rendered_numbers(block_type, block):
    """Question numbers a block ACTUALLY renders — for note/table that means
    real `{{N}}` tokens only, not the loose prefix fallback the validator
    tolerates (a prefix without a token draws no input box in the player)."""
    if block_type in ("note", "table"):
        nums = []
        for row in block.get("rows") or []:
            cells = row if block_type == "table" else [row]
            for cell in cells or []:
                nums.extend(int(m) for m in BLANK_TOKEN_RE.findall(str(cell)))
        return nums
    return [n for n in _question_numbers_in_block(block_type, block) if isinstance(n, int)]


def canonicalize_inline_blanks(data, total_questions):
    """Recover blanks the model left as printed markers instead of `{{N}}` tokens.

    The single most common extraction slip: a note/summary/table blank comes back
    as the page's own "**6** ……………" — the bold question number and the dotted
    line copied verbatim — rather than the `{{6}}` token the player turns into an
    input box. Left alone, the question renders as dead dots the candidate cannot
    fill, and validation reports it missing.

    This rewrites "<number><leader>" markers in note/table rows to `{{number}}`,
    but only for numbers that are (a) within 1..total_questions and (b) not
    already present as a real token or field anywhere — so it recovers genuinely
    missing questions without ever touching correct data or a stray number in the
    prose (which has no leader after it).

    Returns (data, number_of_blanks_recovered).
    """
    if not isinstance(data, dict):
        return data, 0

    containers = (data.get("parts") or []) + (data.get("sections") or [])

    present = set()
    for container in containers:
        for block in container.get("blocks") or []:
            present.update(_rendered_numbers(block.get("type"), block))

    missing = {n for n in range(1, total_questions + 1) if n not in present}
    if not missing:
        return data, 0

    consumed = set()

    def _sub(text):
        def repl(match):
            num = int(match.group(1))
            if num in missing and num not in consumed:
                consumed.add(num)
                return "{{%d}}" % num
            return match.group(0)
        return _INLINE_BLANK_RE.sub(repl, str(text))

    for container in containers:
        for block in container.get("blocks") or []:
            btype = block.get("type")
            if btype == "note":
                block["rows"] = [_sub(row) for row in block.get("rows") or []]
            elif btype == "table":
                block["rows"] = [
                    [_sub(cell) for cell in (row or [])]
                    for row in block.get("rows") or []
                ]

    return data, len(consumed)


def canonicalize_matching_answers(data):
    """Turn lettered or Roman-numeral pool answers into the pool entry they point at.

    Real answer keys report these as the printed letter — "B", "E", "I" — or,
    for heading-match questions, a Roman numeral — "i", "vii", "iv". Our pool
    holds the option text itself, so a raw letter/numeral would fail validation
    and, worse, score every candidate wrong.

    Applies to any block carrying a pool: matching, and note/table blocks whose
    blanks are filled from a printed word list.

    A letter/numeral is only treated as an index when it isn't already a valid
    pool value, so blocks whose options genuinely are "A"/"B"/"C" are left
    untouched.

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

                stripped = answer.strip()

                # Roman numeral index — i → pool[0], ii → pool[1], …
                if stripped.lower() in _ROMAN:
                    index = _ROMAN[stripped.lower()] - 1  # 1-based → 0-based
                # Single letter index — A → pool[0], B → pool[1], …
                elif len(stripped) == 1 and stripped.isalpha():
                    index = ord(stripped.upper()) - ord("A")
                else:
                    continue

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