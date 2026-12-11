"""Internal HTTP API. The Rust gateway is the only caller."""
from __future__ import annotations
import hmac
import os
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .config import resolve_service_secret, service_secret_from_env
from .errors import FlowError
from .access import GENERIC_REQUEST, redeem_code, request_code
from .mailer import mailer_from_env
from .service import (
    apply_command, connect, start_document, start_inquiry, start_payout, start_purchase, start_quote, start_ticket,
)
from . import worker
from .observe import REQUEST_ID, Timer, accept_request_id, log_http

REVIEW_ROLES = {"reviewer", "operator", "admin"}


class StartIn(BaseModel):
    accessToken: Optional[str] = Field(default=None, min_length=20, max_length=200)


class CommandIn(BaseModel):
    command: str
    instanceId: Optional[str] = None
    accessToken: Optional[str] = None
    reason: Optional[str] = None
    answers: Optional[dict] = None
    idempotencyKey: Optional[str] = None
    amountCents: Optional[int] = None


class PayoutIn(BaseModel):
    compensationIds: list[str] = Field(default_factory=list)


class AccessIn(BaseModel):
    email: str = ""
    code: str = ""
    clientKey: str = ""


def create_app(database_url: Optional[str] = None, service_secret: Optional[str] = None, start_worker: Optional[bool] = None) -> FastAPI:
    db_url = database_url if database_url is not None else os.environ.get("DATABASE_URL", "")
    secret = service_secret if service_secret is not None else service_secret_from_env()
    app = FastAPI(title="solob-flow", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def _correlate(request: Request, call_next):
        rid = accept_request_id(request.headers.get("x-solob-request-id"))
        token = REQUEST_ID.set(rid)
        timer = Timer()
        try:
            response = await call_next(request)
        finally:
            REQUEST_ID.reset(token)
        response.headers["x-solob-request-id"] = rid
        log_http("solob-flow", rid, request.method, request.url.path, response.status_code, timer.ms())
        return response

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

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "service": "solob-flow", "check": "live"}

    @app.get("/readyz")
    def readyz():
        return health()

    @app.get("/metrics")
    def metrics():
        try:
            with connect(db_url) as conn:
                conn.execute("SELECT set_config('app.staff', '1', false)")
                runs = conn.execute("SELECT status, COUNT(*) AS n FROM workflow_runs GROUP BY status").fetchall()
                dead = conn.execute("SELECT COUNT(*) AS n FROM step_jobs WHERE status='dead'").fetchone()["n"]
                pending = conn.execute("SELECT COUNT(*) AS n FROM step_jobs WHERE status='pending'").fetchone()["n"]
                calls = conn.execute("SELECT COUNT(*) AS n FROM ai_calls").fetchone()["n"]
                duration = conn.execute("SELECT COALESCE(SUM(duration_ms), 0) AS n FROM ai_calls").fetchone()["n"]
                wait = conn.execute(
                    """SELECT COUNT(*) AS n,
                              COALESCE(MAX(EXTRACT(EPOCH FROM (now() - created_at))), 0) AS oldest
                       FROM human_tasks WHERE status='pending'"""
                ).fetchone()
        except Exception:
            return PlainTextResponse("solob_flow_up 0\n", status_code=503)
        oldest = int(wait["oldest"] or 0)
        lines = [
            "solob_flow_up 1",
            f"solob_step_jobs_dead {dead}",
            f"solob_step_jobs_pending {pending}",
            f"solob_ai_calls {calls}",
            f"solob_ai_duration_ms {int(duration or 0)}",
            "# No token count and no cost are stored. Neither is emitted.",
            f"solob_human_tasks_pending {wait['n']}",
            f"solob_human_wait_oldest_seconds {oldest}",
        ]
        for row in runs:
            status = str(row["status"]).replace('"', "")
            lines.append(f'solob_workflow_runs{{status="{status}"}} {row["n"]}')
        text = "\n".join(lines) + "\n"
        return PlainTextResponse(text, media_type="text/plain; version=0.0.4")

    @app.post("/v1/support/tickets/{ticket_id}/start")
    def start_support_ticket(ticket_id: str, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return start_ticket(conn, ticket_id)

    @app.post("/v1/purchasing/requests/{request_id}/start")
    def start_purchase_request(request_id: str, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return start_purchase(conn, request_id)

    @app.post("/v1/finance/documents/{document_id}/start")
    def start_finance_document(document_id: str, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return start_document(conn, document_id)

    @app.post("/v1/finance/payouts/start")
    def start_finance_payout(
        body: PayoutIn,
        x_solob_service_secret: str = Header(default=""),
        x_solob_user_id: str = Header(default=""),
        x_solob_user_role: str = Header(default=""),
        x_solob_user_email: str = Header(default=""),
    ):
        authorized(x_solob_service_secret)
        if not x_solob_user_id:
            raise FlowError(403, "FORBIDDEN_ROLE", "Ce compte ne peut pas ouvrir un lot.")
        actor = {"id": x_solob_user_id, "role": x_solob_user_role, "email": x_solob_user_email}
        with connect(db_url) as conn:
            return start_payout(conn, actor, body.compensationIds)

    @app.post("/v1/quotes/{inquiry_id}/start")
    def start_sales(inquiry_id: str, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return start_quote(conn, inquiry_id)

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
            if x_solob_user_role not in REVIEW_ROLES | {"contributor", "student", "teacher", "org_client", "finance"}:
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
                amount_cents=body.amountCents,
            )
        return JSONResponse(payload, status_code=status)

    @app.post("/v1/access/request")
    def access_request(body: AccessIn, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        try:
            mailer = mailer_from_env()
        except RuntimeError:
            return {"ok": True, "message": GENERIC_REQUEST}
        with connect(db_url) as conn:
            try:
                return request_code(conn, body.email, body.clientKey or "unknown", mailer)
            except RuntimeError:
                return {"ok": True, "message": GENERIC_REQUEST}

    @app.post("/v1/access/redeem")
    def access_redeem(body: AccessIn, x_solob_service_secret: str = Header(default="")):
        authorized(x_solob_service_secret)
        with connect(db_url) as conn:
            return redeem_code(conn, body.email, body.code, body.clientKey or "unknown")

    run_worker = start_worker if start_worker is not None else os.environ.get("APP_ENV", "").lower() != "test"
    if run_worker:
        @app.on_event("startup")
        def _boot() -> None:
            worker.start(db_url)

    return app


app = create_app()
