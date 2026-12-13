"""French notices for Flow events. Email stays simulated until SMTP credentials exist."""
from __future__ import annotations

from .handlers import new_id
from .mailer import smtp_ready, mailer_from_env

TEMPLATES = {
    "validation_pending": (
        "Validation en attente",
        "Une étape attend une personne. Aucun message n'est parti vers l'extérieur.",
    ),
    "amount_modified": (
        "Montant modifié",
        "Un montant a été modifié. La validation de la comptabilité est à refaire. Aucun prix n'est ajouté ici.",
    ),
    "step_dead": (
        "Étape en échec",
        "Une étape automatique est arrêtée. Un administrateur peut la relancer. Aucun message n'est parti.",
    ),
    "sales_reminder_j3": (
        "Relance J+3 retenue",
        "L'échéance J+3 est atteinte. La relance reste retenue. Aucun message n'est parti vers le demandeur.",
    ),
    "sales_reminder_j7": (
        "Relance J+7 retenue",
        "L'échéance J+7 est atteinte. La relance reste retenue. Aucun message n'est parti vers le demandeur.",
    ),
    "interview_reminder": (
        "Entretien à confirmer",
        "Un créneau a été noté. Aucun agenda n'est relié. Aucun message n'est parti.",
    ),
}


def _opted_out(conn, user_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM notification_opt_outs WHERE user_id=%s",
        (user_id,),
    ).fetchone()
    return row is not None


def _people(conn, roles: tuple[str, ...]) -> list:
    return conn.execute(
        "SELECT id, email FROM users WHERE role = ANY(%s) AND is_active",
        (list(roles),),
    ).fetchall()


def deliver(conn, kind: str, roles: tuple[str, ...]) -> int:
    subject, body = TEMPLATES[kind]
    ready = smtp_ready()
    mailer = mailer_from_env() if ready else None
    n = 0
    for person in _people(conn, roles):
        uid = person["id"]
        conn.execute(
            """INSERT INTO notifications (id, user_id, category, title, message, link_path)
               VALUES (%s,%s,%s,%s,%s,'/notifications')""",
            (new_id("ntf"), uid, kind, subject, body),
        )
        if _opted_out(conn, uid):
            status = "opt_out"
        elif ready and mailer is not None and person.get("email"):
            try:
                mailer.send(person["email"], subject, body)
                status = "sent"
            except Exception:
                status = "simulated"
        else:
            status = "simulated"
        conn.execute(
            """INSERT INTO notice_dispatches (id, user_id, kind, status, subject, body)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (new_id("ntf"), uid, kind, status, subject, body),
        )
        n += 1
    return n


def pending(conn, inst) -> None:
    finance = inst.current_step in {
        "finance_amount", "finance_review", "first_approval", "second_approval",
    }
    roles = ("finance",) if finance else ("reviewer", "operator", "admin")
    deliver(conn, "validation_pending", roles)


def amount_modified(conn) -> None:
    deliver(conn, "amount_modified", ("finance",))


def step_dead(conn) -> None:
    deliver(conn, "step_dead", ("admin",))


def timer(conn, kind: str) -> None:
    mapped = {
        "relance_j3": "sales_reminder_j3",
        "relance_j7": "sales_reminder_j7",
        "interview_reminder": "interview_reminder",
    }.get(kind)
    if mapped:
        deliver(conn, mapped, ("reviewer", "operator", "admin"))


def interview(conn) -> None:
    deliver(conn, "interview_reminder", ("reviewer", "operator", "admin"))
