"""Postgres-backed poller. The API also drives steps; this resumes work, fires timers, and does not send held mail."""
from __future__ import annotations
import logging
import os
import threading

from .service import connect, kick_pending

log = logging.getLogger("solob_flow.worker")
_stop = threading.Event()


def loop(url: str) -> None:
    while not _stop.wait(2.0):
        try:
            with connect(url) as conn:
                kick_pending(conn)
        except Exception:
            log.exception("flow worker tick failed")


def start(url: str) -> None:
    if not url or os.environ.get("FLOW_WORKER", "1") == "0":
        return
    threading.Thread(target=loop, args=(url,), name="flow-worker", daemon=True).start()


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise SystemExit("DATABASE_URL is required for the flow worker.")
    loop(url)


if __name__ == "__main__":
    main()
