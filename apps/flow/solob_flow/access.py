"""Passwordless access to a staffing dossier.

One-time code, 15 minutes, single use, stored as SHA-256, compared in constant time.
Five failed attempts in 15 minutes for the same email or the same IP locks further checks.
Responses never say whether the email matches a dossier.
"""
from __future__ import annotations
import hashlib
import hmac
import secrets

from psycopg.types.json import Json

from .errors import FlowError
from .handlers import new_id
from .mailer import Mailer

GENERIC_REQUEST = "Si un dossier correspond à cette adresse, un code a été envoyé."
GENERIC_CODE = "Code invalide ou expiré."
LOCK_AFTER = 5


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _locked(conn, email: str, ip_key: str) -> bool:
    row = conn.execute(
        """SELECT
             (SELECT COUNT(*) FROM flow_access_failures WHERE email=%s AND created_at > now() - interval '15 minutes') AS by_email,
             (SELECT COUNT(*) FROM flow_access_failures WHERE ip_key=%s AND created_at > now() - interval '15 minutes') AS by_ip""",
        (email, ip_key),
    ).fetchone()
    return int(row["by_email"]) >= LOCK_AFTER or int(row["by_ip"]) >= LOCK_AFTER


def _recent_requests(conn, email: str, ip_key: str) -> int:
    row = conn.execute(
        """SELECT
             (SELECT COUNT(*) FROM flow_access_requests WHERE email=%s AND created_at > now() - interval '15 minutes') AS by_email,
             (SELECT COUNT(*) FROM flow_access_requests WHERE ip_key=%s AND created_at > now() - interval '15 minutes') AS by_ip""",
        (email, ip_key),
    ).fetchone()
    return max(int(row["by_email"]), int(row["by_ip"]))


def request_code(conn, email: str, ip_key: str, mailer: Mailer) -> dict:
    email = _normalize_email(email)
    if "@" not in email or len(email) > 200:
        return {"ok": True, "message": GENERIC_REQUEST}
    if _recent_requests(conn, email, ip_key) >= LOCK_AFTER or _locked(conn, email, ip_key):
        return {"ok": True, "message": GENERIC_REQUEST}
    conn.execute(
        "INSERT INTO flow_access_requests (email, ip_key) VALUES (%s,%s)",
        (email, ip_key or "unknown"),
    )
    inquiry = conn.execute(
        """SELECT id FROM public_inquiries
           WHERE kind='talent' AND service='staffing' AND lower(email)=%s
           ORDER BY created_at DESC LIMIT 1""",
        (email,),
    ).fetchone()
    if inquiry:
        code = secrets.token_hex(4)
        with conn.transaction():
            conn.execute(
                """INSERT INTO flow_access_codes (id, email, code_hash, expires_at)
                   VALUES (%s,%s,%s, now() + interval '15 minutes')""",
                (new_id("cod"), email, _hash(code)),
            )
            subject = "Code de suivi SOLOB"
            body = (
                "Votre code de suivi est : {code}\n"
                "Il expire dans 15 minutes et ne sert qu'une fois.\n"
                "Si vous n'avez pas demandé ce code, ignorez ce message."
            ).format(code=code)
            status = mailer.send(email, subject, body)
            stored = body if status == "logged" else "Code de suivi envoyé. Le code n'est pas recopié ici."
            conn.execute(
                """INSERT INTO flow_outbox (id, to_email, subject, body, status, sent_at)
                   VALUES (%s,%s,%s,%s,%s, CASE WHEN %s='held' THEN NULL ELSE now() END)""",
                (new_id("out"), email, subject, stored, status, status),
            )
            inst = conn.execute(
                """SELECT id FROM flow_instances
                   WHERE definition_key='staffing_language_mission' AND subject_id=%s""",
                (inquiry["id"],),
            ).fetchone()
            if inst:
                conn.execute(
                    """INSERT INTO flow_events (instance_id, step, event_type, payload)
                       VALUES (%s,'access','access_code_requested',%s)""",
                    (inst["id"], Json({"ip": ip_key})),
                )
    return {"ok": True, "message": GENERIC_REQUEST}


def redeem_code(conn, email: str, code: str, ip_key: str) -> dict:
    email = _normalize_email(email)
    if _locked(conn, email, ip_key):
        raise FlowError(403, "CODE_REJECTED", GENERIC_CODE)
    rows = conn.execute(
        """SELECT id, code_hash FROM flow_access_codes
           WHERE email=%s AND used_at IS NULL AND expires_at > now()
           ORDER BY created_at DESC LIMIT 5""",
        (email,),
    ).fetchall()
    digest = _hash(code or "")
    matched = None
    for row in rows:
        if hmac.compare_digest(row["code_hash"], digest):
            matched = row
            break
    if not matched:
        conn.execute(
            "INSERT INTO flow_access_failures (email, ip_key) VALUES (%s,%s)",
            (email, ip_key or "unknown"),
        )
        raise FlowError(403, "CODE_REJECTED", GENERIC_CODE)
    inquiry = conn.execute(
        """SELECT i.id AS inquiry_id, f.id AS instance_id
           FROM public_inquiries i
           JOIN flow_instances f ON f.subject_id=i.id AND f.definition_key='staffing_language_mission'
           WHERE i.kind='talent' AND lower(i.email)=%s
           ORDER BY i.created_at DESC LIMIT 1""",
        (email,),
    ).fetchone()
    if not inquiry:
        conn.execute("INSERT INTO flow_access_failures (email, ip_key) VALUES (%s,%s)", (email, ip_key or "unknown"))
        raise FlowError(403, "CODE_REJECTED", GENERIC_CODE)
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        updated = conn.execute(
            "UPDATE flow_access_codes SET used_at=now() WHERE id=%s AND used_at IS NULL RETURNING id",
            (matched["id"],),
        ).fetchone()
        if not updated:
            raise FlowError(403, "CODE_REJECTED", GENERIC_CODE)
        conn.execute(
            "UPDATE flow_access_sessions SET revoked_at=now() WHERE email=%s AND revoked_at IS NULL",
            (email,),
        )
        conn.execute(
            """INSERT INTO flow_access_sessions (id, instance_id, email, token_hash, expires_at)
               VALUES (%s,%s,%s,%s, now() + interval '12 hours')""",
            (new_id("fas"), inquiry["instance_id"], email, _hash(token)),
        )
        conn.execute(
            """INSERT INTO flow_events (instance_id, step, event_type, payload)
               VALUES (%s,'access','access_session_started',%s)""",
            (inquiry["instance_id"], Json({"ip": ip_key})),
        )
    return {"ok": True, "sessionToken": token, "instanceId": inquiry["instance_id"]}


def session_instance_id(conn, token: str) -> str | None:
    if not token:
        return None
    row = conn.execute(
        """SELECT instance_id FROM flow_access_sessions
           WHERE token_hash=%s AND revoked_at IS NULL AND expires_at > now()""",
        (_hash(token),),
    ).fetchone()
    return row["instance_id"] if row else None
