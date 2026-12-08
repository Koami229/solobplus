"""In-process port of solob-grade. Scores are Unicode code points and ASCII-lower keywords.

std::round half-away-from-zero is used for positive scores. Python's round() is not.
"""
from __future__ import annotations
import math


def _trimmed_len(text: str) -> int:
    return len(text.strip(" \t\r\n\f\v"))


def _round2(value: float) -> float:
    return math.floor(value * 100.0 + 0.5) / 100.0


def grade_answer(max_points: float, keywords: list[str], answer: str) -> tuple[float, list[int]]:
    cap = 0.0 if max_points < 0 else max_points
    points = 0.0
    length = _trimmed_len(answer)
    if length >= 40:
        points += cap * 0.5
    elif length >= 15:
        points += cap * 0.3
    folded = answer.lower()
    matched = []
    for index, keyword in enumerate(keywords):
        if keyword and keyword.lower() in folded:
            matched.append(index)
    ratio = 0.5 if not keywords else len(matched) / len(keywords)
    points += cap * 0.5 * ratio
    return _round2(min(max(points, 0.0), cap)), matched


def grade(questions: list[dict], answers: list[str], max_score: float) -> dict:
    ceiling = max_score if max_score > 0 else 20.0
    total = 0.0
    rows = []
    for index, question in enumerate(questions):
        points, matched = grade_answer(
            float(question.get("maxPoints", 0)),
            [str(k) for k in question.get("expectedKeywords", [])],
            answers[index] if index < len(answers) else "",
        )
        total += points
        rows.append({"points": points, "matchedIndices": matched})
    score = _round2(min(max(total, 0.0), ceiling))
    percent = _round2(score / ceiling * 100.0)
    level = "strong" if percent >= 75 else "partial" if percent >= 50 else "needs_work"
    return {"score": score, "maxScore": ceiling, "percent": percent, "feedbackLevel": level, "questions": rows}
