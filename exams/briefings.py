"""Per-skill briefing shown immediately before that part of the mock exam.

Each briefing pairs a short official-style explainer video with the handful of
rules a candidate actually needs at that moment. Kept as data (not three near
identical templates) so the wording stays consistent and adding a skill is a
dict entry.

`video_id` is a YouTube id; the template embeds it through youtube-nocookie.
"""

ORDER = ["listening", "reading", "writing"]

BRIEFINGS = {
    "listening": {
        "skill": "Listening",
        "duration": "About 30 minutes",
        "summary": "Four parts, 40 questions. The recording plays once.",
        "video_id": "tBZZpM_TvQE",
        "points": [
            "The recording plays <b>once only</b> — you cannot pause, rewind or replay it.",
            "Answer as you listen. The parts play straight through, one after another.",
            "Moving between parts does not stop the recording, so keep up with the audio.",
            "Check your spelling — a misspelled answer is marked wrong.",
            "Watch the word limit in each instruction (e.g. <i>ONE WORD ONLY</i>).",
        ],
    },
    "reading": {
        "skill": "Reading",
        "duration": "60 minutes",
        "summary": "Three passages, 40 questions.",
        "video_id": "qe32O5eeFik",
        "points": [
            "You have <b>60 minutes</b> for all three passages — no extra transfer time.",
            "The timer keeps running if you switch away, so stay on the test.",
            "Roughly 20 minutes per passage. Don't get stuck on one question.",
            "Answers must come from the passage, not from your own knowledge.",
            "Copy words exactly as they appear — spelling counts.",
        ],
    },
    "writing": {
        "skill": "Writing",
        "duration": "60 minutes",
        "summary": "Two tasks. Task 2 is worth twice as much as Task 1.",
        "video_id": "X1i6dT-GWkE",
        "points": [
            "Spend about <b>20 minutes on Task 1</b> and <b>40 minutes on Task 2</b>.",
            "Task 1: at least <b>150 words</b>. Task 2: at least <b>250 words</b>.",
            "Task 2 carries <b>double the marks</b>, so never leave it unfinished.",
            "Write in full sentences and paragraphs — notes and bullet points lose marks.",
            "Answer the question that was asked; a memorised essay scores poorly.",
        ],
    },
}


def get(part):
    """The briefing for one part, with its position in the exam."""
    briefing = dict(BRIEFINGS[part])
    briefing["part"] = part
    briefing["step"] = ORDER.index(part) + 1
    briefing["total_steps"] = len(ORDER)
    return briefing
