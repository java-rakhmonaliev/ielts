"""
Server-side re-scoring for submitted answers.

The generated test HTML scores client-side for its own instant-feedback flow,
but in a graded session that score is forgeable (the whole answer key sits in
the page). So the submit endpoint ignores whatever score the browser claims and
re-derives it here from the test's stored answer_key. This mirrors the client's
normalize() so the two agree on a clean submission.
"""

import re


def word_count(text):
    """Count words the same way the Writing page does (whitespace-split of the
    trimmed plain text). Recomputed server-side so the stored count doesn't rely
    on the browser's number."""
    return len((text or "").split())


def normalize(value):
    s = str(value if value is not None else "").strip().lower()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"^the ", "", s)
    return s


def accepted_variants(correct):
    """Every spelling that counts as right for one question.

    A key entry may be a single string, a list, or a string holding
    alternatives — real papers write these as "September/Sept",
    "colour OR color", or "(the) library". So:

      * a list  -> each item is accepted;
      * "/" or " OR " -> alternatives, each accepted;
      * "(...)"  -> optional text, accepted both with and without it.

    Returns a set of normalised strings; the answer matches if it is in there.
    """
    if correct is None:
        return set()
    raw = correct if isinstance(correct, (list, tuple)) else [correct]

    parts = []
    for item in raw:
        text = str(item)
        for alt in re.split(r"\s+OR\s+|/|\s*\|\s*", text, flags=re.IGNORECASE):
            alt = alt.strip()
            if alt:
                parts.append(alt)

    variants = set()
    for alt in parts:
        # With the optional text, and without it: "(the) library" accepts both
        # "the library" and "library".
        with_optional = alt.replace("(", "").replace(")", "")
        without_optional = re.sub(r"\([^)]*\)", " ", alt)
        variants.add(normalize(with_optional))
        variants.add(normalize(without_optional))
    variants.discard("")
    return variants


def is_correct(student_answer, correct):
    """True when the student's answer matches any accepted variant."""
    given = normalize(student_answer)
    if not given:
        return False
    return given in accepted_variants(correct)


def question_numbers(extracted_data):
    """All question numbers present in a test, derived from its answer_key."""
    answer_key = (extracted_data or {}).get("answer_key") or {}
    nums = []
    for k in answer_key:
        try:
            nums.append(int(k))
        except (TypeError, ValueError):
            continue
    return sorted(nums)


def _iter_blocks(extracted_data):
    for container in (extracted_data.get("parts") or []) + (extracted_data.get("sections") or []):
        for block in container.get("blocks") or []:
            yield block


def multi_select_groups(extracted_data):
    """Question numbers that belong to one 'choose TWO/THREE' block.

    Returns a list of number-lists, one per multi_mcq block. These are scored as
    a set — a candidate earns a mark for each correct letter they picked,
    regardless of which slot it landed in — so the order they were chosen in
    never matters.
    """
    groups = []
    for block in _iter_blocks(extracted_data or {}):
        if block.get("type") == "multi_mcq":
            nums = [n for n in (block.get("nums") or []) if isinstance(n, int)]
            if nums:
                groups.append(nums)
    return groups


def _letter_set(values):
    """Normalised, de-duplicated, non-empty letters from an iterable."""
    return {normalize(v) for v in values if normalize(v)}


def score_answers(extracted_data, answers, include_nums=None):
    """Return (correct_count, total) for `answers` against the stored key.

    answers: dict of {question_number(str or int): student_answer}.
    include_nums: optional iterable limiting which questions count (for a
        partial practice drill). Defaults to every question in the answer_key.

    'Choose TWO/THREE' questions (multi_mcq) are scored as a set: one mark per
    correct letter selected, so identifying the right options in any order earns
    full marks. Every other question is scored individually.
    """
    extracted_data = extracted_data or {}
    answer_key = extracted_data.get("answer_key") or {}
    answers = answers or {}
    nums = list(include_nums) if include_nums is not None else question_numbers(extracted_data)
    numset = set(nums)

    correct = 0
    grouped = set()
    for group in multi_select_groups(extracted_data):
        in_scope = [n for n in group if n in numset]
        if not in_scope:
            continue
        grouped.update(in_scope)
        # The whole block's letters (marks are fungible across the group), but
        # only count as many as are actually in scope for a partial drill.
        want = _letter_set(answer_key.get(str(n)) for n in group)
        got = _letter_set(answers.get(str(n), answers.get(n)) for n in group)
        correct += min(len(want & got), len(in_scope))

    for n in nums:
        if n in grouped:
            continue
        if is_correct(answers.get(str(n), answers.get(n)), answer_key.get(str(n))):
            correct += 1
    return correct, len(nums)
