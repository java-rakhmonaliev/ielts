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


def score_answers(extracted_data, answers, include_nums=None):
    """Return (correct_count, total) for `answers` against the stored key.

    answers: dict of {question_number(str or int): student_answer}.
    include_nums: optional iterable limiting which questions count (for a
        partial practice drill). Defaults to every question in the answer_key.
    """
    answer_key = (extracted_data or {}).get("answer_key") or {}
    answers = answers or {}
    nums = list(include_nums) if include_nums is not None else question_numbers(extracted_data)
    correct = 0
    for n in nums:
        key = str(n)
        if is_correct(answers.get(key, answers.get(n)), answer_key.get(key)):
            correct += 1
    return correct, len(nums)
