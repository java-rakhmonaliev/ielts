"""IELTS band conversion.

Raw Listening/Reading scores are reported out of 40 and converted to bands with
the standard Academic conversion tables. Writing combines Task 1 and Task 2 with
the official weighting (Task 2 counts double). Overall is the mean of the four
skills, rounded by the IELTS rule.

Every band here is an approximation of an official result: the raw-score tables
vary slightly between real papers, so treat output as a close estimate (+/- 0.5).
"""

from decimal import Decimal

# (minimum raw score, band) — highest first, so the first match wins.
LISTENING_TABLE = [
    (39, 9.0), (37, 8.5), (35, 8.0), (32, 7.5), (30, 7.0), (26, 6.5),
    (23, 6.0), (18, 5.5), (16, 5.0), (13, 4.5), (10, 4.0), (6, 3.5), (4, 3.0),
]

READING_TABLE = [
    (39, 9.0), (37, 8.5), (35, 8.0), (33, 7.5), (30, 7.0), (27, 6.5),
    (23, 6.0), (19, 5.5), (15, 5.0), (13, 4.5), (10, 4.0), (8, 3.5), (6, 3.0),
]

LISTENING = "listening"
READING = "reading"


def raw_to_band(raw, skill):
    """Convert a raw score out of 40 to a band.

    Returns None when the raw score is below the bottom of the table — those are
    too low to convert reliably, and reporting a band would invent precision the
    conversion doesn't have.
    """
    if raw is None:
        return None
    table = LISTENING_TABLE if skill == LISTENING else READING_TABLE
    for minimum, band in table:
        if raw >= minimum:
            return band
    return None


def round_half_band(value):
    """Round to the nearest half band, IELTS-style.

    A remainder of exactly .25 rounds up to .5 and .75 up to the next whole
    band, which is why this can't just be Python's round().
    """
    if value is None:
        return None
    whole = int(value)
    fraction = value - whole
    if fraction < 0.25:
        return float(whole)
    if fraction < 0.75:
        return whole + 0.5
    return float(whole + 1)


def writing_band(task1_band, task2_band):
    """Combine the two writing tasks: Task 2 counts double."""
    if task1_band is None or task2_band is None:
        return None
    combined = (float(task1_band) + 2 * float(task2_band)) / 3
    return round_half_band(combined)


def overall_band(listening, reading, writing, speaking):
    """Mean of the four skill bands, rounded by the IELTS rule.

    Returns None unless all four are present — an overall band computed from a
    missing skill would misrepresent the candidate.
    """
    skills = [listening, reading, writing, speaking]
    if any(s is None for s in skills):
        return None
    return round_half_band(sum(float(s) for s in skills) / 4)


def overall_present(values):
    """Mean of just the skill bands that are present, IELTS-rounded.

    Used by self-serve online mocks, which have no Speaking — the overall is
    the average of the three skills actually sat (Listening/Reading/Writing).
    """
    present = [float(v) for v in values if v is not None]
    if not present:
        return None
    return round_half_band(sum(present) / len(present))


def fmt(band):
    """Bands always read as one decimal place ('7.0', not '7')."""
    if band is None:
        return "—"
    return f"{float(band):.1f}"


def to_decimal(band):
    """For storing a computed band on a DecimalField."""
    return None if band is None else Decimal(str(float(band)))
