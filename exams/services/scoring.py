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


def block_question_numbers(block):
    """Every question number in a block, whatever its type."""
    kind = block.get("type")
    if kind in ("note", "table"):
        if kind == "note":
            cells = block.get("rows") or []
        else:
            cells = [cell for row in block.get("rows") or [] for cell in row or []]
        nums = []
        for cell in cells:
            nums.extend(int(m) for m in re.findall(r"\{\{\s*(\d+)\s*\}\}", str(cell)))
        return nums
    if kind == "mcq":
        return [q.get("num") for q in block.get("questions") or [] if q.get("num") is not None]
    if kind == "multi_mcq":
        return [n for n in block.get("nums") or [] if isinstance(n, int)]
    if kind == "matching":
        return [s.get("num") for s in block.get("slots") or [] if s.get("num") is not None]
    return []


def answer_options(extracted_data):
    """question number -> the list of options its answer is one of.

    Multiple choice indexes into its own options; matching and word-bank
    completion draw from a printed pool. In every one of those, the page
    submits one representation — the letter clicked, or the pool item dragged —
    while a real answer key may print the other. Scoring has to accept either,
    or a question everyone got right is marked wrong for everyone.

    Questions answered by typing have no options and are compared as text.
    """
    options = {}
    for block in _iter_blocks(extracted_data or {}):
        kind = block.get("type")
        if kind == "mcq":
            for question in block.get("questions") or []:
                num = question.get("num")
                if num is not None and question.get("options"):
                    options[num] = question["options"]
            continue
        if kind == "multi_mcq":
            block_options = block.get("options") or []
        else:
            block_options = block.get("pool") or []
        if block_options:
            for num in block_question_numbers(block):
                options[num] = block_options
    return options


def canonical_choice(value, options):
    """Reduce a multiple-choice answer to the letter of the option it means.

    The page submits the letter the candidate clicked ("a"), but a real answer
    key prints the option itself — "TRUE", "NOT GIVEN", or the wording of the
    choice. Both have to reduce to the same thing, or every True/False/Not
    Given question is marked wrong no matter what the candidate put.

    Anything that matches neither a valid letter nor an option is returned as
    plain normalised text, so a malformed key still compares literally instead
    of silently becoming "no answer".
    """
    text = normalize(value)
    if not text:
        return ""
    if len(text) == 1 and text.isalpha():
        index = ord(text) - ord("a")
        if 0 <= index < len(options):
            return text
    for index, option in enumerate(options):
        if normalize(option) == text:
            return chr(ord("a") + index)
    return text


def answer_matches(given, correct, options):
    """True when a submitted answer earns the mark.

    Multiple choice is compared by which option was meant; everything else by
    the accepted spellings of the key.
    """
    if options:
        chosen = canonical_choice(given, options)
        if not chosen:
            return False
        wanted = correct if isinstance(correct, (list, tuple)) else [correct]
        return any(chosen == canonical_choice(c, options) for c in wanted)
    return is_correct(given, correct)


def _choice_set(values, options):
    """Canonical, de-duplicated, non-empty choices from an iterable."""
    return {canonical_choice(v, options) for v in values} - {""}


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

    options_by_num = answer_options(extracted_data)

    correct = 0
    grouped = set()
    for group in multi_select_groups(extracted_data):
        in_scope = [n for n in group if n in numset]
        if not in_scope:
            continue
        grouped.update(in_scope)
        options = options_by_num.get(group[0]) or []
        # The whole block's choices (marks are fungible across the group), but
        # only count as many as are actually in scope for a partial drill.
        want = _choice_set((answer_key.get(str(n)) for n in group), options)
        got = _choice_set((answers.get(str(n), answers.get(n)) for n in group), options)
        correct += min(len(want & got), len(in_scope))

    for n in nums:
        if n in grouped:
            continue
        given = answers.get(str(n), answers.get(n))
        if answer_matches(given, answer_key.get(str(n)), options_by_num.get(n)):
            correct += 1
    return correct, len(nums)
