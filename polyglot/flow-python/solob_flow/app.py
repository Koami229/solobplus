"""Internal HTTP API. The Rust gateway is the only caller."""
from __future__ import annotations
import hmac
import os
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import resolve_service_secret, service_secret_from_env
from .errors import FlowError
from .service import apply_command, connect, start_inquiry
from . import worker

REVIEW_ROLES = {"reviewer", "operator", "admin"}


class StartIn(BaseModel):
    accessToken: str = Field(min_length=20, max_length=200)


class CommandIn(BaseModel):
    command: str
    instanceId: Optional[str] = None
    accessToken: Optional[str] = None
    reason: Optional[str] = None
    answers: Optional[dict] = None
    idempotencyKey: Optional[str] = None


def create_app(database_url: Optional[str] = None, service_secret: Optional[str] = None, start_worker: Optional[bool] = None) -> FastAPI:
    db_url = database_url if database_url is not None else os.environ.get("DATABASE_URL", "")
    secret = service_secret if service_secret is not None else service_secret_from_env()
    app = FastAPI(title="solob-flow", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(FlowError)
    async def _flow_error(_: Request, e: FlowError):
        return JSONResponse({"ok": False, "error": {"code": e.code, "message": e.message}}, status_code=e.status)

    def authorized(header: str) -> None:
        if len(secret) < 32 or not hmac.compare_digest(header.encode(), secret.encode()):
            raise FlowError(401, "SERVICE_UNAUTHENTICATED", "Invalid internal service credentials.")

    @app.get("/health")
    def health():
        try:
            with connect(db_url) as conn:
                conn.execute("SELECT 1")
        except Exception:
            return JSONResponse({"ok": False, "service": "solob-flow"}, status_code=503)
        return {"ok": True, "service": "solob-flow"}

    @app.post("/v1/inquiries/{inquiry_id}/start")
    def start(inquiry_id: str, body: StartIn, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return start_inquiry(conn, inquiry_id, body.accessToken)

    @app.post("/v1/commands")
    def commands(
        body: CommandIn,
        x_solob_service_secret: str = Header(default=""),
        x_solob_user_id: str = Header(default=""),
        x_solob_user_role: str = Header(default=""),
        x_solob_user_email: str = Header(default=""),
    ):
        authorized(x_solob_service_secret)
        actor = None
        if x_solob_user_id:
            if x_solob_user_role not in REVIEW_ROLES | {"contributor", "student", "teacher", "org_client"}:
                raise FlowError(403, "FORBIDDEN_ROLE", "Rôle inconnu.")
            actor = {"id": x_solob_user_id, "role": x_solob_user_role, "email": x_solob_user_email}
        with connect(db_url) as conn:
            status, payload = apply_command(
                conn,
                command=body.command,
                instance_id=body.instanceId,
                access_token=body.accessToken,
                actor=actor,
                reason=body.reason,
                answers=body.answers,
                idempotency_key=body.idempotencyKey,
            )
        return JSONResponse(payload, status_code=status)

    run_worker = start_worker if start_worker is not None else os.environ.get("APP_ENV", "").lower() != "test"
    if run_worker:
        @app.on_event("startup")
        def _boot() -> None:
            worker.start(db_url)

    return app


app = create_app()
