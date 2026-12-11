"""Persist the engine, drive system steps, and apply human commands. Idempotent."""
from __future__ import annotations
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from . import handlers
from .definition import DEFINITIONS, FINANCE, PAYOUT, PURCHASE, SALES, STAFFING, SUPPORT, load_stored, sync
from .engine import Instance, after_handler, decide, wakeup
from .errors import FlowError

log = logging.getLogger("solob_flow")
REVIEW_ROLES = {"reviewer", "operator", "admin"}
FINANCE_ROLE = "finance"
AMOUNT_EDITOR_ROLES = {FINANCE_ROLE, "admin"}
LOCK_OWNER = "flow"


def connect(url: str):
    """The flow API and the worker. The queue is visible; each run is limited to its organisation."""
    if not url:
        raise FlowError(503, "DATABASE_UNAVAILABLE", "Base non configurée.")
    conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    conn.execute("SET ROLE solob_worker")
    conn.execute(
        """SELECT set_config('app.staff', '0', false),
                  set_config('app.queue', '1', false),
                  set_config('app.org_id', '', false)"""
    )
    return conn


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _inst_from(row) -> Instance:
    ctx = row["context"] or {}
    if isinstance(ctx, str):
        import json
        ctx = json.loads(ctx)
    return Instance(
        id=row["id"],
        definition_key=row["definition_key"],
        definition_version=row["definition_version"],
        subject_type=row["subject_type"],
        subject_id=row["subject_id"],
        status=row["status"],
        current_step=row["current_step"],
        context=dict(ctx),
        idempotency_key=row["idempotency_key"],
    )


def requester_id(inst: Instance) -> str | None:
    for key in ("submitted_by", "opened_by", "talent_user_id"):
        value = inst.context.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _forbid_self(actor: dict, inst: Instance) -> None:
    rid = requester_id(inst)
    if actor and rid and actor.get("id") == rid:
        raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas sa propre demande.")


def _load(conn, instance_id: str, lock: bool = False) -> Instance | None:
    from .org import open_run
    open_run(conn, instance_id)
    sql = "SELECT * FROM workflow_runs WHERE id=%s"
    if lock:
        sql += " FOR UPDATE"
    row = conn.execute(sql, (instance_id,)).fetchone()
    return _inst_from(row) if row else None


def _save(conn, inst: Instance) -> None:
    conn.execute(
        """UPDATE workflow_runs SET status=%s, current_step=%s, context=%s, updated_at=now() WHERE id=%s""",
        (inst.status, inst.current_step, Json(inst.context), inst.id),
    )


def _json_state(value):
    return None if value is None else Json(value)


def _event(conn, instance_id: str, step: str, event_type: str, actor_id, actor_role, payload: dict | None = None,
           before=None, after=None) -> None:
    conn.execute(
        """INSERT INTO step_runs
           (instance_id, step, event_type, actor_id, actor_role, payload, before_state, after_state)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (instance_id, step, event_type, actor_id, actor_role, Json(payload or {}), _json_state(before), _json_state(after)),
    )


def _audit_blocked(conn, inst: Instance, actor: dict | None) -> None:
    actor = actor or {}
    conn.execute(
        """INSERT INTO audit_events
           (id, actor_user_id, actor_role, pillar, action, target_type, target_id, status, redacted_metadata_json)
           VALUES (%s,%s,%s,'business','TASK_ASSIGNMENT_BLOCKED_UNVERIFIED_LANGUAGE','FLOW_INSTANCE',%s,'DENIED',%s)""",
        (
            handlers.new_id("aud"),
            actor.get("id"),
            actor.get("role"),
            inst.id,
            Json({"languageCode": inst.context.get("language_code"), "languageVerified": bool(inst.context.get("language_verified"))}),
        ),
    )
    _event(conn, inst.id, inst.current_step, "guard_blocked", actor.get("id"), actor.get("role"), {"code": "UNVERIFIED_LANGUAGE_PROFICIENCY"})


def view(conn, instance_id: str) -> dict:
    inst = _load(conn, instance_id)
    if not inst:
        raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
    ctx = inst.context
    return {
        "ok": True,
        "instanceId": inst.id,
        "status": inst.status,
        "step": inst.current_step,
        "languageVerified": bool(ctx.get("language_verified")),
        "scorePercent": ctx.get("score_percent"),
        "attemptsUsed": ctx.get("attempts_used") or 0,
        "attemptsRemaining": ctx.get("attempts_remaining"),
        "amountCents": ctx.get("amount_minor"),
        "currency": ctx.get("currency") or "USD",
        "taskId": ctx.get("task_id"),
        "definition": inst.definition_key,
    }


def _store_token(conn, instance_id: str, token: str) -> None:
    conn.execute(
        """INSERT INTO flow_access_tokens (instance_id, token_hash, expires_at)
           VALUES (%s,%s, now() + interval '30 days')
           ON CONFLICT (instance_id) DO UPDATE SET token_hash=EXCLUDED.token_hash, expires_at=EXCLUDED.expires_at""",
        (instance_id, token_hash(token)),
    )


def start_inquiry(conn, inquiry_id: str, access_token: str | None = None) -> dict:
    key = f"inquiry:{inquiry_id}"
    row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
    if row:
        if access_token:
            with conn.transaction():
                _store_token(conn, row["id"], access_token)
        drive(conn, row["id"])
        return view(conn, row["id"])
    inquiry = conn.execute(
        "SELECT id FROM public_inquiries WHERE id=%s AND kind='talent' AND service='staffing'",
        (inquiry_id,),
    ).fetchone()
    if not inquiry:
        raise FlowError(404, "INQUIRY_NOT_FOUND", "Candidature introuvable.")
    inst_id = handlers.new_id("flw")
    token = access_token or secrets.token_urlsafe(32)
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO workflow_runs
                   (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
                   VALUES (%s,%s,%s,'public_inquiry',%s,'running','intake','{}'::jsonb,%s)""",
                (inst_id, STAFFING.key, STAFFING.version, inquiry_id, key),
            )
            _store_token(conn, inst_id, token)
            _event(conn, inst_id, "intake", "instance_started", None, None, {"inquiryId": inquiry_id})
    except psycopg.errors.UniqueViolation:
        row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
        inst_id = row["id"]
        if access_token:
            with conn.transaction():
                _store_token(conn, inst_id, access_token)
    drive(conn, inst_id)
    return view(conn, inst_id)


def _backoff_seconds(attempts: int) -> int:
    if os.environ.get("APP_ENV", "").lower() == "test":
        return 0
    return min(max(attempts, 1), 30)


def _reclaim(conn) -> None:
    with conn.transaction():
        conn.execute(
            """UPDATE step_jobs SET status='pending', locked_at=NULL, updated_at=now()
               WHERE status='running' AND locked_at < now() - interval '60 seconds'"""
        )


def _defn(inst: Instance, conn=None):
    """Use the version stored for this run. The current file is only the fallback."""
    if conn is not None:
        stored = load_stored(conn, inst.definition_key, inst.definition_version)
        if stored is not None:
            return stored
    try:
        return DEFINITIONS[inst.definition_key]
    except KeyError as e:
        raise FlowError(500, "UNKNOWN_DEFINITION", "Définition inconnue.") from e


def _open_approval(conn, inst: Instance) -> None:
    conn.execute(
        """INSERT INTO human_tasks (id, instance_id, step, status, requester_id)
           VALUES (%s,%s,%s,'pending',%s)
           ON CONFLICT (instance_id, step) DO NOTHING""",
        (handlers.new_id("apr"), inst.id, inst.current_step, requester_id(inst)),
    )
    from .notify import pending
    pending(conn, inst)


def drive(conn, instance_id: str) -> dict:
    sync(conn)
    _reclaim(conn)
    for _ in range(12):
        claimed = _claim(conn, instance_id)
        if claimed is None:
            return view(conn, instance_id)
        job_id, handler_name, step_key = claimed
        try:
            with conn.transaction():
                inst = _load(conn, instance_id, lock=True)
                if inst is None or inst.current_step != step_key:
                    conn.execute("UPDATE step_jobs SET status='done', updated_at=now() WHERE id=%s", (job_id,))
                    continue
                outcome = handlers.run(conn, handler_name, inst)
                new_inst = after_handler(_defn(inst, conn), inst, outcome)
                _save(conn, new_inst)
                _event(conn, inst.id, step_key, "handler_completed", None, None, {"next": new_inst.current_step})
                _event(conn, inst.id, new_inst.current_step, "step_entered", None, None, {})
                if new_inst.status == "waiting_human":
                    _open_approval(conn, new_inst)
                conn.execute(
                    "UPDATE step_jobs SET status='done', locked_at=NULL, updated_at=now(), last_error=NULL WHERE id=%s",
                    (job_id,),
                )
        except Exception as e:
            message = e.message if isinstance(e, FlowError) else "Erreur interne du flux."
            code = e.code if isinstance(e, FlowError) else "FLOW_STEP_FAILED"
            with conn.transaction():
                row = conn.execute("SELECT attempts, max_attempts FROM step_jobs WHERE id=%s", (job_id,)).fetchone()
                attempts = row["attempts"] if row else 1
                max_attempts = row["max_attempts"] if row else 5
                dead = attempts >= max_attempts
                conn.execute(
                    """UPDATE step_jobs SET status=%s, last_error=%s, locked_at=NULL, updated_at=now(),
                       available_at=now() + make_interval(secs => %s) WHERE id=%s""",
                    ("dead" if dead else "pending", f"{code}: {message}"[:500], _backoff_seconds(attempts), job_id),
                )
                if dead:
                    conn.execute("UPDATE workflow_runs SET status='failed', updated_at=now() WHERE id=%s", (instance_id,))
                    _event(conn, instance_id, step_key, "step_failed", None, None, {"code": code})
                    from .notify import step_dead
                    step_dead(conn)
            if isinstance(e, FlowError):
                raise
            log.exception("flow step failed")
            raise FlowError(500, "FLOW_STEP_FAILED", "L'étape automatique a échoué.") from e
    raise FlowError(500, "FLOW_STEP_LIMIT", "Trop d'étapes enchaînées.")


def _claim(conn, instance_id: str):
    """Claim the current system step with SKIP LOCKED so two workers do not take the same job."""
    with conn.transaction():
        inst = _load(conn, instance_id, lock=False)
        if inst is None:
            return None
        step = _defn(inst, conn).step(inst.current_step)
        if step.kind != "system" or not step.handler:
            return None
        key = f"{inst.id}:{step.key}"
        conn.execute(
            """INSERT INTO step_jobs (instance_id, step, idempotency_key, status)
               VALUES (%s,%s,%s,'pending')
               ON CONFLICT (idempotency_key) DO NOTHING""",
            (inst.id, step.key, key),
        )
        job = conn.execute("SELECT * FROM step_jobs WHERE idempotency_key=%s", (key,)).fetchone()
        if job["status"] == "done":
            # The step is still the current one, so the previous completion did not advance it.
            conn.execute(
                "UPDATE step_jobs SET status='pending', attempts=0, last_error=NULL, locked_at=NULL, available_at=now(), updated_at=now() WHERE id=%s",
                (job["id"],),
            )
        elif job["status"] == "dead":
            conn.execute("UPDATE workflow_runs SET status='failed', updated_at=now() WHERE id=%s AND status='running'", (inst.id,))
            return None
        elif job["status"] == "running":
            return None
        elif job["status"] != "pending":
            return None
        claimed = conn.execute(
            """UPDATE step_jobs SET status='running', attempts=attempts+1, locked_at=now(), locked_by=%s, updated_at=now()
               WHERE id = (
                 SELECT id FROM step_jobs
                 WHERE id=%s AND status='pending' AND available_at <= now()
                 FOR UPDATE SKIP LOCKED
               )
               RETURNING id""",
            (LOCK_OWNER, job["id"]),
        ).fetchone()
        if not claimed:
            return None
        return claimed["id"], step.handler, step.key


def _require_reviewer(conn, actor: dict) -> None:
    if not actor or actor.get("role") not in REVIEW_ROLES or not actor.get("id"):
        raise FlowError(403, "FORBIDDEN_ROLE", "Seul un relecteur, un opérateur ou un administrateur peut décider.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != actor["role"] or row["role"] not in REVIEW_ROLES:
        raise FlowError(403, "FORBIDDEN_ROLE", "Le compte qui décide n'a pas le rôle requis.")


def _token_ok(conn, instance_id: str, token: str | None) -> bool:
    if not token:
        return False
    digest = token_hash(token)
    row = conn.execute(
        "SELECT token_hash FROM flow_access_tokens WHERE instance_id=%s AND expires_at > now()",
        (instance_id,),
    ).fetchone()
    if row and hmac.compare_digest(row["token_hash"], digest):
        return True
    session = conn.execute(
        """SELECT token_hash FROM flow_access_sessions
           WHERE instance_id=%s AND token_hash=%s AND revoked_at IS NULL AND expires_at > now()""",
        (instance_id, digest),
    ).fetchone()
    return bool(session)


def submit_test(conn, instance_id: str, token: str | None, answers: dict) -> dict:
    if not isinstance(answers, dict) or len(answers) > 10:
        raise FlowError(400, "INVALID_ANSWERS", "Réponses illisibles.")
    if any(len(str(v)) > 4000 for v in answers.values()):
        raise FlowError(400, "ANSWERS_TOO_LARGE", "Une réponse est trop longue.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        if not _token_ok(conn, instance_id, token):
            raise FlowError(403, "BAD_TOKEN", "Ce code de suivi ne correspond pas au dossier.")
        if inst.current_step == "await_test":
            ctx = {**inst.context, "answers": {str(k): str(v) for k, v in answers.items()}}
            new_inst = wakeup(_defn(inst), inst, ctx)
            _save(conn, new_inst)
            _event(conn, inst.id, "await_test", "test_submitted", inst.context.get("talent_user_id"), "contributor", {})
            _event(conn, inst.id, new_inst.current_step, "step_entered", None, None, {})
        elif inst.current_step != "record_result":
            return view(conn, instance_id)
    return drive(conn, instance_id)


def _require_finance(conn, actor: dict) -> None:
    if not actor or actor.get("role") != FINANCE_ROLE or not actor.get("id"):
        raise FlowError(403, "FINANCE_ROLE_REQUIRED", "Seul le rôle Comptabilité et Finance peut approuver un montant.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != FINANCE_ROLE:
        raise FlowError(403, "FINANCE_ROLE_REQUIRED", "Seul le rôle Comptabilité et Finance peut approuver un montant.")


def _decision_step(actor: dict) -> str:
    if actor and actor.get("role") == FINANCE_ROLE:
        return "finance_amount"
    return "human_review"


def _parse_amount(amount_cents) -> int:
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents < 0 or amount_cents > 10**12:
        raise FlowError(400, "INVALID_AMOUNT", "Le montant doit être un entier de cents, saisi par une personne.")
    return amount_cents


def _amount_purpose(inst: Instance) -> str:
    if inst.definition_key == STAFFING.key:
        return "staffing_mission"
    if inst.definition_key == SALES.key:
        return "sales_proposal"
    if inst.definition_key == FINANCE.key:
        return "finance_document"
    if inst.definition_key == SUPPORT.key:
        return "support_ticket"
    if inst.definition_key == PURCHASE.key:
        return "purchase_request"
    raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")


def set_amount(conn, instance_id: str, amount_cents: int, actor: dict) -> dict:
    if not actor or actor.get("role") not in AMOUNT_EDITOR_ROLES or not actor.get("id"):
        raise FlowError(403, "AMOUNT_EDIT_FORBIDDEN", "Seuls la comptabilité et l'administrateur peuvent saisir un montant.")
    amount_cents = _parse_amount(amount_cents)
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != actor["role"]:
        raise FlowError(403, "AMOUNT_EDIT_FORBIDDEN", "Le compte qui saisit le montant n'a pas le rôle requis.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key not in (STAFFING.key, SALES.key, FINANCE.key, SUPPORT.key, PURCHASE.key):
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        if inst.current_step != "finance_amount":
            raise FlowError(409, "NOT_WAITING_FINANCE", "Le montant se saisit quand le dossier attend la comptabilité.")
        if inst.definition_key in (FINANCE.key, SUPPORT.key, PURCHASE.key):
            extracted = inst.context.get("selected_amount_minor") if inst.definition_key != FINANCE.key else None
            if extracted is None:
                extracted = inst.context.get("extracted_amount_minor")
            if extracted is None:
                raise FlowError(409, "MISSING_AMOUNT", "Le document ne contient pas de montant_cents. Aucun montant n'est ajouté.")
            if int(extracted) != amount_cents:
                raise FlowError(
                    409, "AMOUNT_NOT_IN_DOCUMENT",
                    "Le montant saisi n'est pas celui lu dans le document. Une modification passe par la comptabilité, avec un motif.",
                )
        revised = conn.execute(
            "SELECT 1 FROM flow_amount_revisions WHERE instance_id=%s AND change_kind='modify' LIMIT 1",
            (instance_id,),
        ).fetchone()
        if revised:
            raise FlowError(
                409,
                "AMOUNT_LOCKED",
                "Le montant a déjà été modifié. Seule la comptabilité peut le changer, avec un motif.",
            )
        purpose = _amount_purpose(inst)
        ctx = dict(inst.context)
        previous = ctx.get("amount_minor")
        previous_int = None if previous is None else int(previous)
        if previous_int == amount_cents:
            return view(conn, instance_id)
        ctx["amount_minor"] = amount_cents
        ctx["currency"] = "USD"
        ctx["amount_entered_by"] = actor["id"]
        ctx["amount_entered_by_role"] = actor["role"]
        inst = inst.clone(context=ctx)
        _save(conn, inst)
        conn.execute(
            """INSERT INTO flow_amounts
               (id, instance_id, purpose, amount_minor, currency, entered_by, entered_at, status)
               VALUES (%s,%s,%s,%s,'USD',%s,now(),'pending')
               ON CONFLICT (instance_id, purpose) DO UPDATE
                 SET amount_minor=EXCLUDED.amount_minor, currency='USD', entered_by=EXCLUDED.entered_by,
                     entered_at=now(), status='pending', finance_approved_by=NULL, finance_approved_at=NULL""",
            (
                handlers.new_id("amt"),
                instance_id,
                purpose,
                amount_cents,
                actor["id"],
            ),
        )
        before_state = None if previous_int is None else {"amountMinor": previous_int, "currency": "USD"}
        after_state = {"amountMinor": amount_cents, "currency": "USD"}
        if previous_int is not None:
            conn.execute(
                """INSERT INTO flow_amount_revisions
                   (id, instance_id, purpose, previous_amount_minor, new_amount_minor, currency,
                    reason, actor_id, actor_role, approval_revoked, change_kind)
                   VALUES (%s,%s,%s,%s,%s,'USD',%s,%s,%s,FALSE,'set')""",
                (
                    handlers.new_id("amr"),
                    instance_id,
                    purpose,
                    previous_int,
                    amount_cents,
                    "Correction de la saisie initiale.",
                    actor["id"],
                    actor["role"],
                ),
            )
            _event(
                conn, instance_id, "finance_amount", "amount_corrected", actor["id"], actor["role"],
                {"currency": "USD", "previousAmountMinor": previous_int, "amountMinor": amount_cents, "purpose": purpose},
                before=before_state, after=after_state,
            )
            handlers._audit(
                conn, actor["id"], actor["role"], "AMOUNT_CORRECTED", "FLOW_INSTANCE", instance_id, "SUCCESS",
                {"currency": "USD", "previousAmountMinor": previous_int, "amountMinor": amount_cents, "purpose": purpose},
                before=before_state, after=after_state,
            )
        else:
            _event(
                conn, instance_id, "finance_amount", "amount_entered", actor["id"], actor["role"],
                {"currency": "USD", "amountMinor": amount_cents, "purpose": purpose},
                after=after_state,
            )
            handlers._audit(
                conn, actor["id"], actor["role"], "AMOUNT_ENTERED", "FLOW_INSTANCE", instance_id, "SUCCESS",
                {"currency": "USD", "amountMinor": amount_cents, "purpose": purpose},
                after=after_state,
            )
        if purpose == "finance_document":
            conn.execute(
                "UPDATE finance_invoices SET amount_minor=%s, currency='USD', status='pending' WHERE instance_id=%s",
                (amount_cents, instance_id),
            )
    return view(conn, instance_id)


def _assert_modify_window(conn, inst: Instance, purpose: str) -> None:
    if purpose in ("support_ticket", "purchase_request"):
        allowed = ("finance_amount", "reply_review", "resolved") if purpose == "support_ticket" else (
            "finance_amount", "delay_review", "ordered",
        )
        if inst.current_step not in allowed:
            raise FlowError(
                409, "AMOUNT_WINDOW_CLOSED",
                "Le montant se modifie à l'étape comptable, ou tant que le dossier n'est pas refusé.",
            )
        return
    if purpose == "finance_document":
        if inst.current_step not in ("finance_amount", "paid_simulated", "reminder_held"):
            raise FlowError(
                409, "AMOUNT_WINDOW_CLOSED",
                "Le montant d'une facture se modifie à l'étape comptable, ou après le paiement simulé tant qu'il reste simulé.",
            )
        live = conn.execute(
            """SELECT 1 FROM finance_payments p
               JOIN finance_invoices i ON i.id = p.invoice_id
               WHERE i.instance_id=%s AND p.provider_mode <> 'DISABLED_NO_LIVE_TRANSFER'""",
            (inst.id,),
        ).fetchone()
        if live:
            raise FlowError(409, "AMOUNT_WINDOW_CLOSED", "Un paiement réel est enregistré. Le montant ne se modifie pas ici.")
        return
    if purpose == "sales_proposal":
        sent = conn.execute(
            "SELECT sent_at FROM flow_proposals WHERE instance_id=%s",
            (inst.id,),
        ).fetchone()
        if inst.current_step not in ("finance_amount", "await_send") or (sent and sent["sent_at"] is not None):
            raise FlowError(
                409,
                "AMOUNT_WINDOW_CLOSED",
                "Le montant d'une vente se modifie jusqu'à l'enregistrement de l'envoi.",
            )
        return
    if inst.current_step == "assign_mission":
        raise FlowError(
            409,
            "AMOUNT_WINDOW_CLOSED",
            "L'affectation est en cours. Le montant se modifie avant l'affectation, ou après, tant que les paiements liés sont en attente.",
        )
    if inst.current_step not in ("finance_amount", "done"):
        raise FlowError(
            409,
            "AMOUNT_WINDOW_CLOSED",
            "Le montant de staffing se modifie pendant l'étape comptable, et après l'affectation tant que les paiements liés sont en attente.",
        )


def modify_amount(conn, instance_id: str, amount_cents: int, reason: str, actor: dict) -> dict:
    """Finance replaces an amount already entered. The previous value is kept in history."""
    if not actor or actor.get("role") != FINANCE_ROLE or not actor.get("id"):
        raise FlowError(403, "AMOUNT_MODIFY_FORBIDDEN", "Seul le rôle Comptabilité et Finance peut modifier un montant.")
    amount_cents = _parse_amount(amount_cents)
    reason = (reason or "").strip()
    if not reason:
        raise FlowError(400, "REASON_REQUIRED", "Indiquez le motif de la modification du montant.")
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != FINANCE_ROLE:
        raise FlowError(403, "AMOUNT_MODIFY_FORBIDDEN", "Seul le rôle Comptabilité et Finance peut modifier un montant.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key not in (STAFFING.key, SALES.key, FINANCE.key, SUPPORT.key, PURCHASE.key):
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        purpose = _amount_purpose(inst)
        _assert_modify_window(conn, inst, purpose)
        previous_step = inst.current_step
        ctx = dict(inst.context)
        previous = ctx.get("amount_minor")
        if previous is None:
            raise FlowError(
                409,
                "AMOUNT_NOT_ENTERED",
                "Aucun montant n'est encore saisi. La saisie initiale reste ouverte à la comptabilité et à l'administrateur.",
            )
        previous = int(previous)
        if previous == amount_cents:
            raise FlowError(409, "AMOUNT_UNCHANGED", "Ce montant est déjà enregistré. Indiquez un montant différent.")
        task_id = ctx.get("task_id")
        if task_id:
            payments = conn.execute(
                "SELECT payment_status FROM compensation_records WHERE task_id=%s FOR UPDATE",
                (task_id,),
            ).fetchall()
            if any(item["payment_status"] != "PENDING" for item in payments):
                raise FlowError(
                    409,
                    "AMOUNT_WINDOW_CLOSED",
                    "Le montant ne se modifie plus : un enregistrement de paiement lié n'est plus en attente.",
                )
        approval = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step='finance_amount' FOR UPDATE",
            (instance_id,),
        ).fetchone()
        approval_in_force = (
            previous_step != "finance_amount"
            or bool(ctx.get("finance_approved_by"))
            or (approval is not None and approval["status"] == "approved")
        )
        ctx["amount_minor"] = amount_cents
        ctx["currency"] = "USD"
        if approval_in_force:
            ctx.pop("finance_approved_by", None)
            ctx.pop("finance_approved_at", None)
            inst = inst.clone(status="waiting_human", current_step="finance_amount", context=ctx)
        else:
            inst = inst.clone(context=ctx)
        _save(conn, inst)
        if approval_in_force:
            conn.execute(
                """UPDATE human_tasks
                   SET status='pending', reason=NULL, decided_by=NULL, decided_at=NULL
                   WHERE instance_id=%s AND step='finance_amount' AND status='approved'""",
                (instance_id,),
            )
            _open_approval(conn, inst)
        updated = conn.execute(
            """UPDATE flow_amounts
               SET amount_minor=%s, currency='USD', status='pending',
                   finance_approved_by=NULL, finance_approved_at=NULL
               WHERE instance_id=%s AND purpose=%s
               RETURNING id""",
            (amount_cents, instance_id, purpose),
        ).fetchone()
        if not updated:
            conn.execute(
                """INSERT INTO flow_amounts
                   (id, instance_id, purpose, amount_minor, currency, entered_by, entered_at, status)
                   VALUES (%s,%s,%s,%s,'USD',%s,now(),'pending')""",
                (handlers.new_id("amt"), instance_id, purpose, amount_cents, actor["id"]),
            )
        conn.execute(
            """INSERT INTO flow_amount_revisions
               (id, instance_id, purpose, previous_amount_minor, new_amount_minor, currency,
                reason, actor_id, actor_role, approval_revoked, change_kind)
               VALUES (%s,%s,%s,%s,%s,'USD',%s,%s,%s,%s,'modify')""",
            (
                handlers.new_id("amr"),
                instance_id,
                purpose,
                previous,
                amount_cents,
                reason,
                actor["id"],
                actor["role"],
                approval_in_force,
            ),
        )
        if task_id:
            conn.execute(
                "UPDATE business_tasks SET amount_minor=%s, currency='USD' WHERE id=%s",
                (amount_cents, task_id),
            )
            note = (
                "Montant modifié par la comptabilité. L'approbation précédente est annulée. Aucun virement."
                if approval_in_force
                else "Montant modifié par la comptabilité. Aucun virement."
            )
            conn.execute(
                """UPDATE compensation_records
                   SET amount_minor=%s, currency='USD', updated_at=now(),
                       approved_by_user_id=CASE WHEN %s THEN NULL ELSE approved_by_user_id END,
                       audit_note=%s
                   WHERE task_id=%s AND payment_status='PENDING'""",
                (amount_cents, approval_in_force, note, task_id),
            )
            project_id = ctx.get("project_id")
            if project_id:
                conn.execute(
                    """UPDATE business_projects
                       SET amount_minor=%s, estimated_amount_minor=%s, currency='USD'
                       WHERE id=%s""",
                    (amount_cents, amount_cents, project_id),
                )
        if purpose == "finance_document":
            conn.execute(
                """UPDATE finance_payments SET status='VOID_SIMULATED'
                   WHERE status='SIMULATED' AND invoice_id = (
                     SELECT id FROM finance_invoices WHERE instance_id=%s
                   )""",
                (instance_id,),
            )
            conn.execute(
                "UPDATE finance_invoices SET amount_minor=%s, currency='USD', status='pending' WHERE instance_id=%s",
                (amount_cents, instance_id),
            )
            conn.execute("UPDATE finance_documents SET status='pending' WHERE instance_id=%s", (instance_id,))
        if purpose == "purchase_request":
            conn.execute(
                "UPDATE purchase_orders SET amount_minor=%s, status='a_revalider' WHERE instance_id=%s",
                (amount_cents, instance_id),
            )
            conn.execute(
                """UPDATE finance_documents
                   SET extracted = jsonb_set(extracted, '{extracted_amount_minor}', to_jsonb(%s::bigint), true),
                       status='recorded'
                   WHERE instance_id=%s AND kind='purchase_order'""",
                (amount_cents, instance_id),
            )
        payload = {
            "currency": "USD",
            "previousAmountMinor": previous,
            "newAmountMinor": amount_cents,
            "reason": reason,
            "approvalRevoked": approval_in_force,
            "purpose": purpose,
        }
        amount_before = {"amountMinor": previous, "currency": "USD", "step": previous_step}
        amount_after = {"amountMinor": amount_cents, "currency": "USD", "step": inst.current_step, "approvalRevoked": approval_in_force}
        _event(conn, instance_id, previous_step, "amount_modified", actor["id"], actor["role"], payload,
               before=amount_before, after=amount_after)
        if inst.current_step != previous_step:
            _event(
                conn, instance_id, inst.current_step, "step_entered", actor["id"], actor["role"],
                {"from": previous_step, "cause": "amount_modified"},
            )
        handlers._audit(
            conn, actor["id"], actor["role"], "AMOUNT_MODIFIED", "FLOW_INSTANCE", instance_id, "SUCCESS", payload,
            before=amount_before, after=amount_after,
        )
        from .notify import amount_modified
        amount_modified(conn)
    return view(conn, instance_id)


STAFFING_REVIEW_STEPS = {"offer_review", "test_review", "interview", "human_review", "onboarding"}


def _record_human(conn, inst, new_inst, actor, decision, reason, step, purpose: str = "finance_document") -> None:
    stored = reason or None
    status_name = "approved" if decision == "approve" else "rejected"
    conn.execute(
        """INSERT INTO human_tasks (id, instance_id, step, status, reason, decided_by, decided_at, requester_id)
           VALUES (%s,%s,%s,%s,%s,%s,now(),%s)
           ON CONFLICT (instance_id, step) DO UPDATE
             SET status=EXCLUDED.status, reason=EXCLUDED.reason, decided_by=EXCLUDED.decided_by, decided_at=now(),
                 requester_id=COALESCE(human_tasks.requester_id, EXCLUDED.requester_id)
           WHERE human_tasks.status='pending'""",
        (handlers.new_id("apr"), inst.id, step, status_name, stored, actor["id"], requester_id(inst)),
    )
    before = {"step": step, "status": "pending", "amountMinor": inst.context.get("amount_minor"), "currency": "USD"}
    after = {"step": new_inst.current_step, "status": status_name, "decision": decision, "amountMinor": new_inst.context.get("amount_minor"), "currency": "USD"}
    _event(conn, inst.id, step, "approval_decided", actor["id"], actor["role"],
           {"decision": decision, "amountMinor": new_inst.context.get("amount_minor"), "currency": "USD"},
           before=before, after=after)
    _event(conn, inst.id, new_inst.current_step, "step_entered", actor["id"], actor["role"], {})
    if step == "finance_amount":
        conn.execute(
            """UPDATE flow_amounts SET status=%s, finance_approved_by=%s, finance_approved_at=now()
               WHERE instance_id=%s AND purpose=%s""",
            (status_name, actor["id"], inst.id, purpose),
        )
        handlers._audit(
            conn, actor["id"], actor["role"], "AMOUNT_DECIDED", "FLOW_INSTANCE", inst.id, "SUCCESS",
            {"decision": decision, "currency": "USD", "amountMinor": new_inst.context.get("amount_minor"), "flow": purpose},
            before=before, after=after,
        )


def _decide_finance(conn, instance_id: str, decision: str, reason: str, actor: dict) -> dict:
    _require_finance(conn, actor)
    reason = (reason or "").strip()
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key != FINANCE.key:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        _forbid_self(actor, inst)
        if inst.current_step not in ("finance_review", "finance_amount"):
            raise FlowError(409, "NOT_WAITING_HUMAN", "Ce dossier n'attend pas cette décision.")
        if actor["id"] == inst.context.get("submitted_by"):
            raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre dossier.")
        approval = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step=%s FOR UPDATE",
            (instance_id, inst.current_step),
        ).fetchone()
        if approval and approval["status"] in ("approved", "rejected"):
            return view(conn, instance_id)
        extra = {}
        if inst.current_step == "finance_review":
            extra["reviewed_by"] = actor["id"]
        if inst.current_step == "finance_amount" and decision == "approve":
            extra["finance_approved_by"] = actor["id"]
            extra["finance_approved_at"] = datetime.now(timezone.utc).isoformat()
        step = inst.current_step
        new_inst = decide(_defn(inst, conn), inst, decision, reason, extra)
        _save(conn, new_inst)
        _record_human(conn, inst, new_inst, actor, decision, reason, step)
        if step == "finance_review" and decision == "approve" and new_inst.current_step in ("confirm_statement", "record_support"):
            pass
    return drive(conn, instance_id)


def _decide_payout(conn, instance_id: str, decision: str, reason: str, actor: dict) -> dict:
    _require_finance(conn, actor)
    reason = (reason or "").strip()
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key != PAYOUT.key:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        _forbid_self(actor, inst)
        if inst.current_step not in ("first_approval", "second_approval"):
            raise FlowError(409, "NOT_WAITING_HUMAN", "Ce lot n'attend pas cette décision.")
        if actor["id"] == inst.context.get("opened_by"):
            raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre lot.")
        approval = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step=%s FOR UPDATE",
            (instance_id, inst.current_step),
        ).fetchone()
        if approval and approval["status"] in ("approved", "rejected"):
            return view(conn, instance_id)
        extra = {}
        if inst.current_step == "first_approval" and decision == "approve":
            extra["first_approver"] = actor["id"]
        if inst.current_step == "second_approval" and decision == "approve":
            extra["second_approver"] = actor["id"]
        step = inst.current_step
        new_inst = decide(_defn(inst, conn), inst, decision, reason, extra)
        if step == "first_approval" and decision == "approve":
            conn.execute(
                "UPDATE finance_payout_batches SET first_approver=%s WHERE instance_id=%s",
                (actor["id"], instance_id),
            )
        if step == "second_approval" and decision == "approve":
            conn.execute(
                "UPDATE finance_payout_batches SET second_approver=%s WHERE instance_id=%s",
                (actor["id"], instance_id),
            )
        _save(conn, new_inst)
        _record_human(conn, inst, new_inst, actor, decision, reason, step)
    return drive(conn, instance_id)


def _require_desk(conn, actor: dict) -> None:
    allowed = REVIEW_ROLES | {FINANCE_ROLE}
    if not actor or actor.get("role") not in allowed or not actor.get("id"):
        raise FlowError(403, "FORBIDDEN_ROLE", "Ce compte ne peut pas valider cette étape.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != actor["role"]:
        raise FlowError(403, "FORBIDDEN_ROLE", "Ce compte ne peut pas valider cette étape.")


def _decide_ops(conn, instance_id: str, decision: str, reason: str, actor: dict) -> dict:
    reason = (reason or "").strip()
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key not in (SUPPORT.key, PURCHASE.key):
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        if inst.current_step == "finance_amount":
            _require_finance(conn, actor)
        elif inst.current_step in ("reply_review", "delay_review"):
            _require_desk(conn, actor)
        else:
            raise FlowError(409, "NOT_WAITING_HUMAN", "Ce dossier n'attend pas cette décision.")
        _forbid_self(actor, inst)
        if actor["id"] == inst.context.get("submitted_by"):
            raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre dossier.")
        approval = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step=%s FOR UPDATE",
            (instance_id, inst.current_step),
        ).fetchone()
        if approval and approval["status"] in ("approved", "rejected"):
            return view(conn, instance_id)
        extra = {}
        if inst.current_step == "finance_amount" and decision == "approve":
            extra["finance_approved_by"] = actor["id"]
            extra["finance_approved_at"] = datetime.now(timezone.utc).isoformat()
        if inst.current_step in ("reply_review", "delay_review") and decision == "approve":
            extra["reviewed_by"] = actor["id"]
        step = inst.current_step
        new_inst = decide(_defn(inst, conn), inst, decision, reason, extra)
        _save(conn, new_inst)
        _record_human(conn, inst, new_inst, actor, decision, reason, step, _amount_purpose(inst))
    return drive(conn, instance_id)


def decide_human(conn, instance_id: str, decision: str, reason: str, actor: dict, flags: dict | None = None) -> dict:
    peek = _load(conn, instance_id)
    if peek and peek.definition_key in (SUPPORT.key, PURCHASE.key):
        return _decide_ops(conn, instance_id, decision, reason, actor)
    if peek and peek.definition_key == FINANCE.key:
        return _decide_finance(conn, instance_id, decision, reason, actor)
    if peek and peek.definition_key == PAYOUT.key:
        return _decide_payout(conn, instance_id, decision, reason, actor)
    if peek and peek.definition_key == SALES.key:
        return _decide_sales(conn, instance_id, decision, reason, actor)
    if peek and peek.current_step == "finance_amount":
        target = "finance_amount"
        _require_finance(conn, actor)
    elif peek and peek.current_step in STAFFING_REVIEW_STEPS:
        if actor and actor.get("role") == FINANCE_ROLE:
            raise FlowError(403, "FORBIDDEN_ROLE", "La comptabilité n'approuve pas cette étape. Elle approuve le montant.")
        target = peek.current_step
        _require_reviewer(conn, actor)
    else:
        target = _decision_step(actor)
        if target == "finance_amount":
            _require_finance(conn, actor)
        else:
            _require_reviewer(conn, actor)
    reason = (reason or "").strip()
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    try:
        with conn.transaction():
            inst = _load(conn, instance_id, lock=True)
            if inst is None or inst.definition_key != STAFFING.key:
                raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
            if inst.current_step == "finance_amount" and actor.get("role") != FINANCE_ROLE:
                raise FlowError(403, "FINANCE_ROLE_REQUIRED", "Seul le rôle Comptabilité et Finance peut approuver un montant.")
            _forbid_self(actor, inst)
            if inst.current_step == "human_review" and actor.get("role") == FINANCE_ROLE:
                raise FlowError(403, "FORBIDDEN_ROLE", "La comptabilité n'approuve pas la candidature. Elle approuve le montant.")
            approval = conn.execute(
                "SELECT status, reason FROM human_tasks WHERE instance_id=%s AND step=%s FOR UPDATE",
                (instance_id, target),
            ).fetchone()
            if approval and approval["status"] in ("approved", "rejected"):
                same = (approval["status"] == "approved" and decision == "approve") or (
                    approval["status"] == "rejected" and decision == "reject" and (approval["reason"] or "") == reason
                )
                if not same:
                    raise FlowError(409, "ALREADY_DECIDED", "Une décision a déjà été enregistrée.")
            elif inst.current_step != target:
                raise FlowError(409, "NOT_WAITING_HUMAN", "Ce dossier n'est pas en attente de cette décision.")
            else:
                extra = {}
                if target == "human_review" and decision == "approve":
                    extra = {"approved_by": actor["id"], "approved_by_role": actor["role"]}
                if target == "interview" and decision == "approve":
                    extra["interview_slot"] = (reason or "").strip()
                    extra["interview_reminder"] = "non_planifie"
                    from .notify import interview as notify_interview
                    notify_interview(conn)
                if target == "onboarding" and decision == "approve":
                    for key in ("checklist_contract", "checklist_consent", "checklist_payment"):
                        extra[key] = bool((flags or {}).get(key) is True)
                if target == "finance_amount" and decision == "approve":
                    extra["finance_approved_by"] = actor["id"]
                    extra["finance_approved_at"] = datetime.now(timezone.utc).isoformat()
                new_inst = decide(STAFFING, inst, decision, reason, extra)
                _save(conn, new_inst)
                stored = reason or None
                status_name = "approved" if decision == "approve" else "rejected"
                conn.execute(
                    """INSERT INTO human_tasks (id, instance_id, step, status, reason, decided_by, decided_at, requester_id)
                       VALUES (%s,%s,%s,%s,%s,%s,now(),%s)
                       ON CONFLICT (instance_id, step) DO UPDATE
                         SET status=EXCLUDED.status, reason=EXCLUDED.reason, decided_by=EXCLUDED.decided_by, decided_at=now(),
                             requester_id=COALESCE(human_tasks.requester_id, EXCLUDED.requester_id)
                       WHERE human_tasks.status='pending'""",
                    (handlers.new_id("apr"), instance_id, target, status_name, stored, actor["id"], requester_id(inst)),
                )
                decided_before = {
                    "step": target, "status": "pending",
                    "amountMinor": inst.context.get("amount_minor"), "currency": inst.context.get("currency") or "USD",
                }
                decided_after = {
                    "step": new_inst.current_step, "status": status_name, "decision": decision,
                    "amountMinor": new_inst.context.get("amount_minor"), "currency": new_inst.context.get("currency") or "USD",
                }
                _event(
                    conn, instance_id, target, "approval_decided", actor["id"], actor["role"],
                    {"decision": decision, "amountMinor": new_inst.context.get("amount_minor"), "currency": new_inst.context.get("currency")},
                    before=decided_before, after=decided_after,
                )
                _event(conn, instance_id, new_inst.current_step, "step_entered", actor["id"], actor["role"], {})
                if target == "onboarding" and decision == "approve":
                    conn.execute(
                        """UPDATE staffing_checklist_items
                           SET confirmed_by=%s, confirmed_at=now()
                           WHERE instance_id=%s AND confirmed_at IS NULL""",
                        (actor["id"], instance_id),
                    )
                if target == "finance_amount":
                    conn.execute(
                        """UPDATE flow_amounts SET status=%s, finance_approved_by=%s, finance_approved_at=now()
                           WHERE instance_id=%s AND purpose='staffing_mission'""",
                        (status_name, actor["id"], instance_id),
                    )
                    handlers._audit(
                        conn, actor["id"], actor["role"], "AMOUNT_DECIDED", "FLOW_INSTANCE", instance_id, "SUCCESS",
                        {"decision": decision, "currency": "USD", "amountMinor": new_inst.context.get("amount_minor")},
                        before=decided_before, after=decided_after,
                    )
    except FlowError as e:
        if e.code == "UNVERIFIED_LANGUAGE_PROFICIENCY":
            with conn.transaction():
                inst = _load(conn, instance_id)
                if inst:
                    _audit_blocked(conn, inst, actor)
        raise
    return drive(conn, instance_id)


def start_quote(conn, inquiry_id: str) -> dict:
    key = f"quote:{inquiry_id}"
    row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
    if row:
        drive(conn, row["id"])
        return view(conn, row["id"])
    inquiry = conn.execute(
        "SELECT id FROM public_inquiries WHERE id=%s AND kind='quote'",
        (inquiry_id,),
    ).fetchone()
    if not inquiry:
        raise FlowError(404, "INQUIRY_NOT_FOUND", "Demande de devis introuvable.")
    inst_id = handlers.new_id("flw")
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO workflow_runs
                   (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
                   VALUES (%s,%s,%s,'public_inquiry',%s,'running','intake','{}'::jsonb,%s)""",
                (inst_id, SALES.key, SALES.version, inquiry_id, key),
            )
            _event(conn, inst_id, "intake", "instance_started", None, None, {"inquiryId": inquiry_id})
    except psycopg.errors.UniqueViolation:
        row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
        inst_id = row["id"]
    drive(conn, inst_id)
    return view(conn, inst_id)


def edit_proposal(conn, instance_id: str, actor: dict, draft: str, category: str | None) -> dict:
    _require_reviewer(conn, actor)
    draft = (draft or "").strip()
    if not draft or len(draft) > 8000:
        raise FlowError(400, "DRAFT_REQUIRED", "Le brouillon relu est vide ou trop long.")
    from .engine import BUSINESS_CATEGORIES
    from .redaction import assert_grounded
    from .sales import assert_no_invention, _source
    if category and category not in BUSINESS_CATEGORIES:
        raise FlowError(400, "CATEGORY_REQUIRED", "Cette catégorie n'est pas dans la liste déjà prévue.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key != SALES.key:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        if inst.current_step != "proposal_review":
            raise FlowError(409, "NOT_WAITING_HUMAN", "Le brouillon se relit avant l'approbation commerciale.")
        source = _source(inst.context)
        assert_no_invention(draft, source)
        assert_grounded(draft, source)
        ctx = dict(inst.context)
        ctx["draft_text"] = draft
        if category:
            ctx["category"] = category
        _save(conn, inst.clone(context=ctx))
        conn.execute(
            "UPDATE flow_proposals SET draft_text=%s, category=COALESCE(%s, category), updated_at=now() WHERE instance_id=%s",
            (draft, category or None, instance_id),
        )
        _event(conn, instance_id, "proposal_review", "draft_edited", actor["id"], actor["role"], {})
    return view(conn, instance_id)


def _decide_sales(conn, instance_id: str, decision: str, reason: str, actor: dict) -> dict:
    reason = (reason or "").strip()
    if len(reason) > 2000:
        raise FlowError(400, "REASON_TOO_LONG", "Le motif dépasse 2 000 caractères.")
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key != SALES.key:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        step = inst.current_step
        if step == "finance_amount":
            _require_finance(conn, actor)
        elif step in ("proposal_review", "await_send", "await_outcome"):
            _require_reviewer(conn, actor)
        else:
            raise FlowError(409, "NOT_WAITING_HUMAN", "Ce dossier n'est pas en attente de cette décision.")
        _forbid_self(actor, inst)
        approval = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step=%s FOR UPDATE",
            (instance_id, step),
        ).fetchone()
        if approval and approval["status"] in ("approved", "rejected"):
            raise FlowError(409, "ALREADY_DECIDED", "Une décision a déjà été enregistrée.")
        extra = {}
        if step == "finance_amount" and decision == "approve":
            extra["finance_approved_by"] = actor["id"]
            extra["finance_approved_at"] = datetime.now(timezone.utc).isoformat()
        if decision in ("won", "lost"):
            extra["outcome_by"] = actor["id"]
        new_inst = decide(SALES, inst, decision, reason, extra)
        _save(conn, new_inst)
        status_name = "rejected" if decision in ("reject", "lost") else "approved"
        conn.execute(
            """INSERT INTO human_tasks (id, instance_id, step, status, reason, decided_by, decided_at, requester_id)
               VALUES (%s,%s,%s,%s,%s,%s,now(),%s)
               ON CONFLICT (instance_id, step) DO UPDATE
                 SET status=EXCLUDED.status, reason=EXCLUDED.reason, decided_by=EXCLUDED.decided_by, decided_at=now(),
                     requester_id=COALESCE(human_tasks.requester_id, EXCLUDED.requester_id)
               WHERE human_tasks.status='pending'""",
            (handlers.new_id("apr"), instance_id, step, status_name, reason or None, actor["id"], requester_id(inst)),
        )
        sales_before = {
            "step": step, "status": "pending",
            "amountMinor": inst.context.get("amount_minor"), "currency": "USD",
        }
        sales_after = {
            "step": new_inst.current_step, "status": status_name, "decision": decision,
            "amountMinor": new_inst.context.get("amount_minor"), "currency": "USD",
        }
        _event(conn, instance_id, step, "approval_decided", actor["id"], actor["role"],
               {"decision": decision, "amountMinor": new_inst.context.get("amount_minor"), "currency": "USD"},
               before=sales_before, after=sales_after)
        if step == "finance_amount":
            conn.execute(
                """UPDATE flow_amounts SET status=%s, finance_approved_by=%s, finance_approved_at=now()
                   WHERE instance_id=%s AND purpose='sales_proposal'""",
                (status_name, actor["id"], instance_id),
            )
            handlers._audit(
                conn, actor["id"], actor["role"], "AMOUNT_DECIDED", "FLOW_INSTANCE", instance_id, "SUCCESS",
                {"decision": decision, "currency": "USD", "amountMinor": new_inst.context.get("amount_minor"), "flow": "sales"},
                before=sales_before, after=sales_after,
            )
    return drive(conn, instance_id)


def apply_command(conn, *, command: str, instance_id: str | None, access_token: str | None, actor: dict | None,
                  reason: str | None, answers: dict | None, idempotency_key: str | None,
                  amount_cents: int | None = None) -> tuple[int, dict]:
    if idempotency_key:
        if len(idempotency_key) > 200:
            raise FlowError(400, "BAD_IDEMPOTENCY_KEY", "Clé d'idempotence trop longue.")
        prev = conn.execute("SELECT http_status, result_json FROM flow_commands WHERE idempotency_key=%s", (idempotency_key,)).fetchone()
        if prev:
            return prev["http_status"], prev["result_json"]
    try:
        if command == "submit_test":
            if not instance_id and access_token:
                row = conn.execute(
                    "SELECT instance_id FROM flow_access_tokens WHERE token_hash=%s AND expires_at > now()",
                    (token_hash(access_token),),
                ).fetchone()
                instance_id = row["instance_id"] if row else None
            if not instance_id:
                raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
            body = submit_test(conn, instance_id, access_token, answers or {})
            status = 200
        elif command in ("approve", "reject", "send", "won", "lost", "pool"):
            if not instance_id:
                raise FlowError(400, "INSTANCE_REQUIRED", "Le dossier est requis.")
            flags = {key: (answers or {}).get(key) is True for key in ("checklist_contract", "checklist_consent", "checklist_payment")}
            body = decide_human(conn, instance_id, command, reason or "", actor or {}, flags)
            status = 200
        elif command == "edit_proposal":
            if not instance_id:
                raise FlowError(400, "INSTANCE_REQUIRED", "Le dossier est requis.")
            payload = answers or {}
            body = edit_proposal(conn, instance_id, actor or {}, str(payload.get("draft") or ""), payload.get("category"))
            status = 200
        elif command == "set_amount":
            if not instance_id:
                raise FlowError(400, "INSTANCE_REQUIRED", "Le dossier est requis.")
            body = set_amount(conn, instance_id, amount_cents, actor or {})
            status = 200
        elif command == "modify_amount":
            if not instance_id:
                raise FlowError(400, "INSTANCE_REQUIRED", "Le dossier est requis.")
            if amount_cents is None:
                raise FlowError(400, "INVALID_AMOUNT", "Le montant doit être un entier de cents, saisi par une personne.")
            body = modify_amount(conn, instance_id, amount_cents, reason or "", actor or {})
            status = 200
        elif command == "retry_step":
            body = retry_dead_step(conn, (answers or {}).get("jobId"), actor or {})
            status = 200
        elif command == "record_reply":
            if not instance_id:
                raise FlowError(400, "INSTANCE_REQUIRED", "Le dossier est requis.")
            body = record_reply(conn, instance_id, actor or {}, reason or "")
            status = 200
        else:
            raise FlowError(400, "UNKNOWN_COMMAND", "Commande inconnue.")
    except FlowError as e:
        body = {"ok": False, "error": {"code": e.code, "message": e.message}}
        status = e.status
        if idempotency_key and status < 500:
            _remember(conn, idempotency_key, instance_id, command, status, body)
        raise
    if idempotency_key:
        _remember(conn, idempotency_key, instance_id, command, status, body)
    return status, body


def _remember(conn, key: str, instance_id, command: str, status: int, body: dict) -> None:
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO flow_commands (idempotency_key, instance_id, command, http_status, result_json)
                   VALUES (%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) DO NOTHING""",
                (key, instance_id, command, status, Json(body)),
            )
    except psycopg.Error:
        log.exception("idempotency write failed")


def record_reply(conn, instance_id: str, actor: dict, note: str) -> dict:
    """A human records that the prospect answered. Later reminders stop. Nothing is sent."""
    _require_reviewer(conn, actor)
    note = (note or "").strip()
    if not note or len(note) > 2000:
        raise FlowError(400, "REASON_REQUIRED", "Indiquez ce que la réponse contient, sans ajouter de fait nouveau.")
    from .sales import _crm
    with conn.transaction():
        inst = _load(conn, instance_id, lock=True)
        if inst is None or inst.definition_key != SALES.key:
            raise FlowError(404, "INSTANCE_NOT_FOUND", "Dossier introuvable.")
        if inst.current_step not in ("await_send", "await_outcome"):
            raise FlowError(409, "NOT_WAITING_HUMAN", "Une réponse se note après le brouillon, avant la clôture.")
        if inst.context.get("reply_at"):
            return view(conn, instance_id)
        ctx = dict(inst.context)
        ctx["reply_at"] = datetime.now(timezone.utc).isoformat()
        ctx["reply_note"] = note
        _save(conn, inst.clone(context=ctx))
        conn.execute(
            "UPDATE timers SET fired_at=now() WHERE instance_id=%s AND fired_at IS NULL",
            (instance_id,),
        )
        _event(conn, instance_id, inst.current_step, "reply_recorded", actor["id"], actor["role"], {"held": True})
        _crm(conn, inst.clone(context=ctx), "reponse", "Réponse enregistrée. Les relances restantes sont arrêtées.")
    return view(conn, instance_id)


def fire_timers(conn, limit: int = 20) -> int:
    """Mark due timers as fired. Reminders stay held: nothing is sent."""
    n = 0
    with conn.transaction():
        rows = conn.execute(
            """SELECT id, instance_id, kind FROM timers
               WHERE fired_at IS NULL AND wake_at <= now()
               ORDER BY wake_at, id
               FOR UPDATE SKIP LOCKED
               LIMIT %s""",
            (limit,),
        ).fetchall()
        for row in rows:
            from .org import open_run
            open_run(conn, row["instance_id"])
            ctx_row = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (row["instance_id"],)).fetchone()
            replied = bool((ctx_row["context"] or {}).get("reply_at")) if ctx_row else False
            note = (
                "Relance arrêtée : une réponse est déjà enregistrée. Aucun message n'est envoyé."
                if replied
                else "Le minuteur est échu. Aucun message n'est envoyé."
            )
            conn.execute("UPDATE timers SET fired_at=now() WHERE id=%s AND fired_at IS NULL", (row["id"],))
            if not replied:
                from .notify import timer as notify_timer
                notify_timer(conn, row["kind"])
            _event(
                conn, row["instance_id"], "timer", "timer_fired", None, None,
                {"timerId": row["id"], "kind": row["kind"], "held": True, "stopped": replied, "note": note},
            )
            n += 1
    return n


def retry_dead_step(conn, job_id, actor: dict) -> dict:
    """An administrator puts a dead step back on the queue. It does not approve anything."""
    if not actor or actor.get("role") != "admin" or not actor.get("id"):
        raise FlowError(403, "ADMIN_REQUIRED", "Seul un administrateur peut relancer une étape en échec.")
    if isinstance(job_id, bool) or job_id is None:
        raise FlowError(400, "JOB_REQUIRED", "L'étape à relancer est requise.")
    if isinstance(job_id, str) and job_id.isdigit():
        job_id = int(job_id)
    if not isinstance(job_id, int) or job_id < 1:
        raise FlowError(400, "JOB_REQUIRED", "L'étape à relancer est requise.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != "admin":
        raise FlowError(403, "ADMIN_REQUIRED", "Seul un administrateur peut relancer une étape en échec.")
    instance_id = None
    with conn.transaction():
        job = conn.execute("SELECT * FROM step_jobs WHERE id=%s FOR UPDATE", (job_id,)).fetchone()
        if not job or job["status"] != "dead":
            raise FlowError(409, "STEP_NOT_DEAD", "Cette étape n'est pas en échec.")
        instance_id = job["instance_id"]
        conn.execute(
            """UPDATE step_jobs
               SET status='pending', attempts=0, last_error=NULL, locked_at=NULL, locked_by=NULL,
                   available_at=now(), updated_at=now()
               WHERE id=%s""",
            (job_id,),
        )
        conn.execute(
            "UPDATE workflow_runs SET status='running', updated_at=now() WHERE id=%s AND status='failed'",
            (instance_id,),
        )
        _event(
            conn, instance_id, job["step"], "step_retried", actor["id"], "admin",
            {"jobId": job_id}, before={"status": "dead"}, after={"status": "pending"},
        )
        handlers._audit(
            conn, actor["id"], "admin", "STEP_RETRIED", "FLOW_STEP", str(job_id), "SUCCESS",
            {"instanceId": instance_id, "step": job["step"]},
            before={"status": "dead"}, after={"status": "pending"},
        )
    return drive(conn, instance_id)


def start_document(conn, document_id: str) -> dict:
    key = f"finance:{document_id}"
    row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
    if row:
        conn.execute(
            "UPDATE finance_documents SET instance_id=%s WHERE id=%s AND instance_id IS NULL",
            (row["id"], document_id),
        )
        drive(conn, row["id"])
        return view(conn, row["id"])
    doc = conn.execute("SELECT * FROM finance_documents WHERE id=%s", (document_id,)).fetchone()
    if not doc:
        raise FlowError(404, "DOCUMENT_NOT_FOUND", "Document introuvable.")
    if not str(doc["source_text"] or "").strip():
        raise FlowError(400, "DOCUMENT_EMPTY", "Le document est vide.")
    inst_id = handlers.new_id("flw")
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO workflow_runs
                   (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
                   VALUES (%s,%s,%s,'finance_document',%s,'running','extract',%s,%s)""",
                (
                    inst_id, FINANCE.key, FINANCE.version, document_id,
                    Json({"document_id": document_id, "submitted_by": doc["submitted_by"], "declared_kind": doc["kind"]}),
                    key,
                ),
            )
            conn.execute("UPDATE finance_documents SET instance_id=%s WHERE id=%s", (inst_id, document_id))
            _event(conn, inst_id, "extract", "instance_started", doc["submitted_by"], None, {"documentId": document_id})
    except psycopg.errors.UniqueViolation:
        row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
        inst_id = row["id"]
    drive(conn, inst_id)
    return view(conn, inst_id)


def _start_text_flow(conn, table: str, document_id: str, definition, subject_type: str, step: str) -> dict:
    key = f"{subject_type}:{document_id}"
    row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
    if row:
        conn.execute(
            f"UPDATE {table} SET instance_id=%s WHERE id=%s AND instance_id IS NULL",
            (row["id"], document_id),
        )
        drive(conn, row["id"])
        return view(conn, row["id"])
    doc = conn.execute(f"SELECT * FROM {table} WHERE id=%s", (document_id,)).fetchone()
    if not doc:
        raise FlowError(404, "DOCUMENT_NOT_FOUND", "Dossier introuvable.")
    if not str(doc["source_text"] or "").strip():
        raise FlowError(400, "DOCUMENT_EMPTY", "Le texte est vide.")
    inst_id = handlers.new_id("flw")
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO workflow_runs
                   (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,'running',%s,%s,%s)""",
                (
                    inst_id, definition.key, definition.version, subject_type, document_id, step,
                    Json({"submitted_by": doc["submitted_by"], "source_text": doc["source_text"]}),
                    key,
                ),
            )
            conn.execute(f"UPDATE {table} SET instance_id=%s WHERE id=%s", (inst_id, document_id))
            _event(conn, inst_id, step, "instance_started", doc["submitted_by"], None, {"documentId": document_id})
    except psycopg.errors.UniqueViolation:
        row = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (key,)).fetchone()
        inst_id = row["id"]
    drive(conn, inst_id)
    return view(conn, inst_id)


def start_ticket(conn, ticket_id: str) -> dict:
    return _start_text_flow(conn, "support_tickets", ticket_id, SUPPORT, "support_ticket", "intake")


def start_purchase(conn, request_id: str) -> dict:
    return _start_text_flow(conn, "purchase_requests", request_id, PURCHASE, "purchase_request", "intake")


def start_payout(conn, actor: dict, compensation_ids: list) -> dict:
    from .finance import check_batch_request
    ids = check_batch_request(conn, actor, compensation_ids)
    inst_id = handlers.new_id("flw")
    key = "payout:" + inst_id
    with conn.transaction():
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES (%s,%s,%s,'finance_payout',%s,'running','open_batch',%s,%s)""",
            (
                inst_id, PAYOUT.key, PAYOUT.version, inst_id,
                Json({"opened_by": actor["id"], "compensation_ids": ids, "currency": "USD"}),
                key,
            ),
        )
        _event(conn, inst_id, "open_batch", "instance_started", actor["id"], actor.get("role"), {"lines": len(ids)})
    drive(conn, inst_id)
    return view(conn, inst_id)


def kick_pending(conn, limit: int = 5) -> int:
    """Start talent inquiries, fire due timers, then resume system steps."""
    n = 0
    try:
        sync(conn)
        n += fire_timers(conn, limit)
    except Exception:
        log.exception("flow schedule failed")
    rows = conn.execute(
        """SELECT i.id FROM public_inquiries i
           WHERE i.kind='talent' AND i.service='staffing'
             AND NOT EXISTS (SELECT 1 FROM workflow_runs f WHERE f.idempotency_key = 'inquiry:' || i.id)
           ORDER BY i.created_at LIMIT %s""",
        (limit,),
    ).fetchall()
    for row in rows:
        try:
            start_inquiry(conn, row["id"], access_token=None)
            n += 1
        except Exception:
            log.exception("kick inquiry %s", row["id"])
    quotes = conn.execute(
        """SELECT i.id FROM public_inquiries i
           WHERE i.kind='quote'
             AND NOT EXISTS (SELECT 1 FROM workflow_runs f WHERE f.idempotency_key = 'quote:' || i.id)
           ORDER BY i.created_at LIMIT %s""",
        (limit,),
    ).fetchall()
    for row in quotes:
        try:
            start_quote(conn, row["id"])
            n += 1
        except Exception:
            log.exception("kick quote %s", row["id"])
    documents = conn.execute(
        """SELECT id FROM finance_documents
           WHERE instance_id IS NULL
           ORDER BY created_at LIMIT %s""",
        (limit,),
    ).fetchall()
    for row in documents:
        try:
            start_document(conn, row["id"])
            n += 1
        except Exception:
            log.exception("kick finance document %s", row["id"])
    for table, starter in (("support_tickets", start_ticket), ("purchase_requests", start_purchase)):
        waiting = conn.execute(
            f"SELECT id FROM {table} WHERE instance_id IS NULL ORDER BY created_at LIMIT %s",
            (limit,),
        ).fetchall()
        for item in waiting:
            try:
                starter(conn, item["id"])
                n += 1
            except Exception:
                log.exception("kick %s %s", table, item["id"])
    stuck = conn.execute(
        """SELECT id FROM workflow_runs
           WHERE status='running' AND updated_at < now() - interval '5 seconds'
           ORDER BY updated_at LIMIT %s""",
        (limit,),
    ).fetchall()
    for row in stuck:
        try:
            drive(conn, row["id"])
            n += 1
        except Exception:
            log.exception("resume %s", row["id"])
    return n
