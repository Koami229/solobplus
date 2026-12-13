"""Correlation id. The log line has no body, secret, or address."""
from __future__ import annotations
import json
import logging
import re
import time

_HEX = re.compile(r"^[0-9a-fA-F]{16}$")
log = logging.getLogger("solob_school")


def accept_request_id(raw: str | None) -> str:
    value = (raw or "").strip()
    if _HEX.match(value):
        return value.lower()
    import secrets
    return secrets.token_hex(8)


def log_http(request_id: str, method: str, path: str, status: int, latency_ms: int) -> None:
    path = path.split("?", 1)[0]
    if "@" in path:
        path = "/"
    log.info(json.dumps({
        "service": "solob-school",
        "request_id": request_id,
        "method": method,
        "path": path,
        "status": status,
        "latency_ms": latency_ms,
    }, ensure_ascii=True))


def ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
