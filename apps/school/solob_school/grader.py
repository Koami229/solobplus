"""In-process School grader. Same scores as solob-grade, without spawning a process."""
from __future__ import annotations
import sys
from pathlib import Path
from .errors import AppError

_GRADING = Path(__file__).resolve().parents[2] / "grading"
if str(_GRADING) not in sys.path:
    sys.path.insert(0, str(_GRADING))
from solobgrade import grade as grade_in_process

DEFAULT_BIN = _GRADING / "build" / "solob-grade"

def _blob(s: str) -> bytes:
    b = s.encode("utf-8")
    return str(len(b)).encode() + b"\n" + b + b"\n"

def encode(questions: list[dict], answers: list[str], max_score: float) -> bytes:
    out = f"SOLOBGRADE1 {float(max_score)!r} {len(questions)}\n".encode()
    for q, a in zip(questions, answers):
        kws = [str(k).lower() for k in q.get("expectedKeywords", [])]
        out += f"{float(q.get('maxPoints', 0))!r} {len(kws)}\n".encode()
        for k in kws: out += _blob(k)
        # Lowercased here with Unicode rules (JS toLowerCase parity); C++ only lowercases ASCII.
        out += _blob(a.lower())
    return out

def grade(questions: list[dict], answers: list[str], max_score: float) -> dict:
    return grade_in_process(questions, answers, max_score)
