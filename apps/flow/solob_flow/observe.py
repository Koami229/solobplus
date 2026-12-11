"""Correlation id and one JSON log line. The line never includes a body, a secret, or an address."""
from __future__ import annotations
import contextvars
import json
import logging
import re
import time

REQUEST_ID = contextvars.ContextVar("solob_request_id", default="")
_HEX = re.compile(r"^[0-9a-fA-F]{16}$")
log = logging.getLogger("solob_flow")


def accept_request_id(raw: str | None) -> str:
    value = (raw or "").strip()
    if _HEX.match(value):
        return value.lower()
    import secrets
    return secrets.token_hex(8)


def log_http(service: str, request_id: str, method: str, path: str, status: int, latency_ms: int) -> None:
    if "@" in path or "?" in path:
        path = path.split("?", 1)[0]
        if "@" in path:
            path = "/"
    log.info(json.dumps({
        "service": service,
        "request_id": request_id,
        "method": method,
        "path": path,
        "status": status,
        "latency_ms": latency_ms,
    }, ensure_ascii=True))


class Timer:
    def __init__(self) -> None:
        self.started = time.perf_counter()

    def ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)
