"""CEFR Multi-level scoring and band conversion.

The State Testing Centre (DTM / Bilimni baholash agentligi) Multilevel examination
scores Listening, Reading, Writing, and Speaking on a 75-point scale per section:
  * 65–75 points: C1
  * 51–64 points: B2
  * 38–50 points: B1
  * Below 38 points: A2 / Below B1

Listening has 35 questions (6 parts), with audio played TWICE.
Reading has 35 questions (5 parts, 60 minutes).
Writing consists of Task 1 (Letter/Email, ~150 words) and Task 2 (Discursive Essay, ~250 words).
"""

from typing import Optional, Tuple, List


def raw_to_cefr_score(raw: Optional[int], total: int = 35) -> Optional[int]:
    """Convert raw correct answers (e.g. out of 35) to the official CEFR 75-point scale."""
    if raw is None or total <= 0:
        return None
    raw_clamped = max(0, min(int(raw), total))
    return int(round((raw_clamped / float(total)) * 75))


def score_to_cefr_level(score_75: Optional[int | float]) -> str:
    """Map a 75-point score to the CEFR level: C1, B2, B1, or A2."""
    if score_75 is None:
        return "—"
    s = float(score_75)
    if s >= 65:
        return "C1"
    if s >= 51:
        return "B2"
    if s >= 38:
        return "B1"
    return "A2"


def band_to_cefr_score(band: Optional[float | int]) -> Optional[int]:
    """Approximate translation from a 0-9 IELTS band to a 0-75 CEFR score."""
    if band is None:
        return None
    b = float(band)
    if b >= 8.5:
        return 75
    if b >= 8.0:
        return 71
    if b >= 7.5:
        return 67
    if b >= 7.0:
        return 61
    if b >= 6.5:
        return 56
    if b >= 6.0:
        return 52
    if b >= 5.5:
        return 47
    if b >= 5.0:
        return 42
    if b >= 4.5:
        return 38
    return 30


def cefr_overall(scores: List[Optional[int | float]]) -> Tuple[Optional[int], str]:
    """Compute overall score (mean of present skills out of 75) and overall CEFR level."""
    present = [float(s) for s in scores if s is not None]
    if not present:
        return None, "—"
    avg = round(sum(present) / len(present))
    return avg, score_to_cefr_level(avg)

