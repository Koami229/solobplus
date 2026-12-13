"""In-process School grader. The C++ binary remains only for the parity check."""
from __future__ import annotations
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from .errors import FlowError

_GRADING = Path(__file__).resolve().parents[2] / "grading"
if str(_GRADING) not in sys.path:
    sys.path.insert(0, str(_GRADING))
from solobgrade import grade as grade_in_process

DEFAULT_BIN = _GRADING / "build" / "solob-grade"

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


def _grader_log(kind: str, questions: list[dict], latency_ms: int, ok: bool) -> None:
    from .observe import REQUEST_ID
    logging.getLogger("solob_flow").info(json.dumps({
        "service": "solob-flow",
        "event": "grader",
        "request_id": REQUEST_ID.get(),
        "grader": kind,
        "questions": len(questions),
        "latency_ms": latency_ms,
        "ok": ok,
    }, ensure_ascii=True))


def grade(questions: list[dict], answers: list[str], max_score: float) -> dict:
    started = time.perf_counter()
    try:
        result = grade_in_process(questions, answers, max_score)
    except Exception:
        _grader_log("python", questions, int((time.perf_counter() - started) * 1000), False)
        raise
    _grader_log("python", questions, int((time.perf_counter() - started) * 1000), True)
    return result


def grade_with_cpp(questions: list[dict], answers: list[str], max_score: float) -> dict:
    binary = os.environ.get("GRADER_BIN") or str(DEFAULT_BIN)
    configured = bool(os.environ.get("GRADER_BIN")) or DEFAULT_BIN.is_file()
    started = time.perf_counter()
    r = subprocess.run([binary], input=encode(questions, answers, max_score), capture_output=True, timeout=5, check=False)
    ok = r.returncode == 0
    _grader_log("cpp" if configured else "cpp_missing", questions, int((time.perf_counter() - started) * 1000), ok)
    if not ok:
        raise FlowError(500, "GRADER_FAILED", "Le moteur C++ a refusé la copie.")
    return json.loads(r.stdout)
