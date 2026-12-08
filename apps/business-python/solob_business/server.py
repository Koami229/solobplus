"""HTTP entry. Internal only: the Rust gateway forwards the user and the service secret."""
from __future__ import annotations
import hmac
import json
import os
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .db import Db
from .errors import Actor, AppError
from .secrets import resolve_service_secret
from .service import BUSINESS_ROLES, CREATED_ACTIONS, BusinessService

SERVICE_NAME = "business-python"
_ID = r"[A-Za-z0-9_-]{1,80}"


def error_body(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


class BusinessApp:
    def __init__(self, url: str, secret: str, storage: Path):
        self.db = Db(url)
        self.svc = BusinessService(self.db, storage)
        self.secret = secret.encode("utf-8")

    def close(self):
        self.db.close()

    def actor(self, headers) -> Actor:
        given = (headers.get("x-solob-service-secret") or "").encode("utf-8")
        if len(self.secret) < 32 or len(given) != len(self.secret) or not hmac.compare_digest(given, self.secret):
            raise AppError(401, "SERVICE_UNAUTHENTICATED", "Invalid internal service credentials.")
        uid = headers.get("x-solob-user-id")
        role = headers.get("x-solob-user-role")
        if uid is None or not str(uid).strip():
            raise AppError(401, "UNAUTHENTICATED", "Authentication required.")
        if role not in BUSINESS_ROLES:
            raise AppError(403, "FORBIDDEN_ROLE", "Role not allowed for SOLOB Business.")
        return Actor(str(uid), role, headers.get("x-solob-user-email") or "")


def _read_body(handler) -> dict:
    length = handler.headers.get("Content-Length")
    if length is not None:
        try:
            n = int(length)
        except ValueError:
            n = 0
        if n > 1024 * 1024:
            raise AppError(413, "PAYLOAD_TOO_LARGE", "Request body too large.")
        raw = handler.rfile.read(n)
    else:
        raw = handler.rfile.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise AppError(413, "PAYLOAD_TOO_LARGE", "Request body too large.")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AppError(400, "VALIDATION_ERROR", "Invalid JSON body.")
    return body


def make_handler(app: BusinessApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._method_not_allowed()

        def do_DELETE(self):
            self._method_not_allowed()

        def _method_not_allowed(self):
            self._send(405, error_body("METHOD_NOT_ALLOWED", "Method not allowed."))

        def _handle(self, method):
            path = self.path.split("?", 1)[0]
            status = 200
            try:
                if path == "/health" and method == "GET":
                    body = {"ok": True, "service": SERVICE_NAME}
                elif path == "/health":
                    raise AppError(405, "METHOD_NOT_ALLOWED", "GET only.")
                elif path == "/projects" and method == "POST":
                    body = app.svc.create_project(app.actor(self.headers), _read_body(self))
                    status = 201
                elif path == "/projects":
                    raise AppError(405, "METHOD_NOT_ALLOWED", "POST only.")
                elif path == "/actions" and method == "POST":
                    actor = app.actor(self.headers)
                    incoming = _read_body(self)
                    action = incoming.get("action") if isinstance(incoming, dict) else ""
                    if action == "create_project":
                        body = app.svc.create_project(actor, incoming)
                    else:
                        body = app.svc.dispatch(actor, incoming)
                    if action in CREATED_ACTIONS:
                        status = 201
                elif path == "/actions":
                    raise AppError(405, "METHOD_NOT_ALLOWED", "POST only.")
                elif method != "GET":
                    raise AppError(405, "METHOD_NOT_ALLOWED", "GET only.")
                elif path == "/workspace":
                    body = app.svc.workspace(app.actor(self.headers))
                elif path.startswith("/tasks/"):
                    body = app.svc.task(app.actor(self.headers), _rid(path, "/tasks/"))
                elif path.startswith("/reports/"):
                    body = app.svc.report(app.actor(self.headers), _rid(path, "/reports/"))
                elif path.startswith("/matches/"):
                    body = app.svc.matches(app.actor(self.headers), _rid(path, "/matches/"))
                elif path.startswith("/files/"):
                    body = app.svc.file(app.actor(self.headers), _rid(path, "/files/"))
                else:
                    raise AppError(404, "NOT_FOUND", "Unknown resource.")
            except AppError as e:
                status, body = e.status, error_body(e.code, str(e))
            except Exception:
                traceback.print_exc()
                status, body = 500, error_body("INTERNAL_ERROR", "Unexpected error.")
            self._send(status, body)

        def _send(self, status, body):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def _rid(path: str, prefix: str) -> str:
    rest = path[len(prefix):]
    import re
    if not re.fullmatch(_ID, rest):
        raise AppError(404, "NOT_FOUND", "Unknown resource.")
    return rest


def start(url: str, secret: str, storage: Path, host: str = "127.0.0.1", port: int = 0):
    app = BusinessApp(url, secret, storage)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.app = app
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    httpd.thread = thread
    return httpd


def stop(httpd):
    httpd.shutdown()
    httpd.server_close()
    httpd.app.close()


def main():
    try:
        secret = resolve_service_secret(os.environ.get("SERVICE_SECRET"), os.environ.get("APP_ENV"))
    except RuntimeError as e:
        print(e, flush=True)
        raise SystemExit(1)
    url = os.environ["DATABASE_URL"]
    host = os.environ.get("BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8102"))
    storage = Path(os.environ.get("LOCAL_STORAGE_DIR", "./data/storage"))
    storage.mkdir(parents=True, exist_ok=True)
    httpd = start(url, secret, storage, host, port)
    print(f"business-python listening on {host}:{httpd.server_address[1]}", flush=True)
    httpd.thread.join()


if __name__ == "__main__":
    main()
