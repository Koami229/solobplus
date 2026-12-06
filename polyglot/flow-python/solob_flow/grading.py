"""SOLOBGRADE1 client. Protocol matches solob_school.grader and the C++ binary."""
from __future__ import annotations
import json
import os
import subprocess
from pathlib import Path

from .errors import FlowError

DEFAULT_BIN = Path(__file__).resolve().parents[2] / "grading-cpp" / "build" / "solob-grade"

# talent_assessments.passing_score column default, and the C++ grader's "strong" band.
PASSING_PERCENT = 75


def _blob(s: str) -> bytes:
    b = s.encode("utf-8")
    return str(len(b)).encode() + b"\n" + b + b"\n"


def encode(questions: list[dict], answers: list[str], max_score: float) -> bytes:
    out = f"SOLOBGRADE1 {float(max_score)!r} {len(questions)}\n".encode()
    for q, a in zip(questions, answers):
        kws = [str(k).lower() for k in q.get("expectedKeywords", [])]
        out += f"{float(q.get('maxPoints', 0))!r} {len(kws)}\n".encode()
        for k in kws:
            out += _blob(k)
        out += _blob(a.lower())
    return out


def grade(questions: list[dict], answers: list[str], max_score: float) -> dict:
    binary = os.environ.get("GRADER_BIN") or str(DEFAULT_BIN)
    try:
        r = subprocess.run([binary], input=encode(questions, answers, max_score), capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(503, "GRADER_UNAVAILABLE", "Le moteur de correction School est indisponible.") from e
    if r.returncode != 0:
        raise FlowError(500, "GRADER_FAILED", "Le moteur de correction School a refusé la copie.")
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise FlowError(500, "GRADER_FAILED", "Le moteur de correction School a renvoyé une réponse illisible.") from e
