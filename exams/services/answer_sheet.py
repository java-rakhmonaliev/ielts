"""
Builds a question-by-question answer sheet for a submitted paper.

This is the evidence behind a score. A student who disputes their result gets
shown exactly what they put for each question and what the paper's key says,
in the paper's own words rather than as raw letters.

Everything here defers to exams.services.scoring for what counts as right, so
the sheet can never disagree with the mark that was actually awarded.
"""

from .scoring import (
    accepted_variants,
    answer_matches,
    answer_options,
    block_question_numbers,
    canonical_choice,
    multi_select_groups,
    normalize,
    question_numbers,
)


def _iter_blocks(extracted_data):
    data = extracted_data or {}
    for container in (data.get("parts") or []) + (data.get("sections") or []):
        for block in container.get("blocks") or []:
            yield block


def _index_blocks(extracted_data):
    """question number -> the block it lives in."""
    index = {}
    for block in _iter_blocks(extracted_data):
        for num in block_question_numbers(block):
            index[num] = block
    return index


def _letter_index(value):
    """'b' or 'B' -> 1. None when the value isn't a single letter."""
    text = str(value or "").strip()
    if len(text) != 1 or not text.isalpha():
        return None
    return ord(text.lower()) - ord("a")


def _options_for(block, num):
    """The option list a question's answer is one of, if it has one."""
    kind = block.get("type") if block else None
    if kind == "multi_mcq":
        return block.get("options") or []
    if kind == "mcq":
        for question in block.get("questions") or []:
            if question.get("num") == num:
                return question.get("options") or []
    if kind in ("matching", "note", "table"):
        return block.get("pool") or []
    return []


def describe(block, num, value):
    """One answer, written the way the paper writes it.

    Multiple choice is stored as a bare letter, which tells a disputing student
    nothing — it is expanded to "B. the option text". A key that prints the
    option itself ("TRUE") is expanded the same way, so the two columns can be
    compared at a glance instead of reading as a mismatch.

    Everything else (typed words, dragged pool items) is already the answer.
    """
    if value is None or str(value).strip() == "":
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(describe(block, num, v) for v in value)
    text = str(value).strip()
    options = _options_for(block, num)
    if options:
        letter = canonical_choice(text, options)
        index = _letter_index(letter)
        if index is not None and 0 <= index < len(options):
            option = options[index]
            # Paragraph matching's pool really is "A"/"B"/"C", which would
            # otherwise print as "A. A".
            if normalize(option) == letter:
                return str(option)
            return f"{letter.upper()}. {option}"
    return text


def _question_text(block, num):
    """A short label for the question, for context in the sheet."""
    if not block:
        return ""
    kind = block.get("type")
    if kind == "mcq":
        for question in block.get("questions") or []:
            if question.get("num") == num:
                return question.get("text") or ""
    if kind == "multi_mcq":
        return block.get("text") or ""
    if kind == "matching":
        for slot in block.get("slots") or []:
            if slot.get("num") == num:
                return slot.get("label") or ""
    return ""


def build_answer_sheet(extracted_data, answers, include_nums=None):
    """Return one row per question (or per 'choose TWO/THREE' group).

    Each row: {label, prompt, given, correct, status, awarded, possible}.
    `status` is one of "correct", "partial", "wrong", "blank".

    'Choose TWO/THREE' questions collapse into a single row, because that is
    how they are marked — as a set, where order never mattered. Showing them as
    two independent rows is exactly the confusion that makes a student think
    they were marked down for picking the right letters in the wrong boxes.
    """
    extracted_data = extracted_data or {}
    answer_key = extracted_data.get("answer_key") or {}
    answers = answers or {}
    nums = sorted(include_nums) if include_nums is not None else question_numbers(extracted_data)
    numset = set(nums)
    blocks = _index_blocks(extracted_data)
    options_by_num = answer_options(extracted_data)

    def given_for(num):
        return answers.get(str(num), answers.get(num))

    rows = []
    grouped = set()

    for group in multi_select_groups(extracted_data):
        in_scope = [n for n in group if n in numset]
        if not in_scope:
            continue
        grouped.update(in_scope)
        block = blocks.get(group[0])
        options = options_by_num.get(group[0]) or []
        want = [answer_key.get(str(n)) for n in group]
        got = [given_for(n) for n in group]
        want_set = {canonical_choice(v, options) for v in want} - {""}
        got_set = {canonical_choice(v, options) for v in got} - {""}
        awarded = min(len(want_set & got_set), len(in_scope))
        rows.append({
            "label": f"{group[0]}–{group[-1]}" if len(group) > 1 else str(group[0]),
            "prompt": _question_text(block, group[0]),
            "given": ", ".join(describe(block, group[0], v) for v in got if str(v or "").strip()),
            "correct": ", ".join(describe(block, group[0], v) for v in want if str(v or "").strip()),
            "status": "blank" if not got_set else (
                "correct" if awarded == len(in_scope) else ("partial" if awarded else "wrong")
            ),
            "awarded": awarded,
            "possible": len(in_scope),
        })

    for num in nums:
        if num in grouped:
            continue
        block = blocks.get(num)
        given = given_for(num)
        correct = answer_key.get(str(num))
        options = options_by_num.get(num)
        ok = answer_matches(given, correct, options)
        # Every spelling the key allows, so "September/Sept" doesn't look like
        # one arbitrary answer was demanded.
        allowed = sorted(accepted_variants(correct))
        shown = describe(block, num, correct)
        if len(allowed) > 1 and not options:
            shown = " / ".join(str(v) for v in (correct if isinstance(correct, (list, tuple)) else [correct]))
        rows.append({
            "label": str(num),
            "prompt": _question_text(block, num),
            "given": describe(block, num, given),
            "correct": shown,
            "status": "correct" if ok else ("blank" if not normalize(given) else "wrong"),
            "awarded": 1 if ok else 0,
            "possible": 1,
        })

    rows.sort(key=lambda r: int(r["label"].split("–")[0]))
    return rows
