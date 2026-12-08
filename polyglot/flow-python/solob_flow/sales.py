"""SOLOB Business sales. Rules score the form. The draft uses only the dossier. No price is invented."""
from __future__ import annotations
import json
import re

from psycopg.types.json import Json

from .engine import BUSINESS_CATEGORIES, Instance
from .errors import FlowError

MONEY = ("FCFA", "XOF", "€", "$", "USD")
DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")


def _ids():
    from .handlers import new_id
    return new_id


def _source(ctx: dict) -> str:
    parts = [
        ctx.get("full_name") or "",
        ctx.get("email") or "",
        ctx.get("organization") or "",
        ctx.get("service") or "",
        ctx.get("languages") or "",
        ctx.get("message") or "",
    ]
    return "\n".join(str(p) for p in parts)


def assert_no_invention(text: str, source: str) -> None:
    for token in MONEY:
        if token in text and token not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite une devise ou un montant absent du dossier.")


def sales_intake(conn, inst: Instance) -> dict:
    row = conn.execute("SELECT * FROM public_inquiries WHERE id=%s AND kind='quote'", (inst.subject_id,)).fetchone()
    if not row:
        raise FlowError(404, "INQUIRY_NOT_FOUND", "Demande de devis introuvable.")
    return {
        "full_name": row["full_name"],
        "email": row["email"],
        "organization": row["organization"] or "",
        "service": row["service"] or "",
        "languages": row["languages"] or "",
        "message": row["message"] or "",
        "research_note": "Aucune source publique n'a été fournie. Aucune fiche entreprise n'est rédigée.",
    }


def sales_qualify(conn, inst: Instance) -> dict:
    del conn
    ctx = inst.context
    required = {
        "nom": ctx.get("full_name"),
        "adresse": ctx.get("email"),
        "message": ctx.get("message"),
        "langues": ctx.get("languages"),
    }
    missing = [label for label, value in required.items() if not str(value or "").strip()]
    filled = len(required) - len(missing)
    completeness = int(round(100 * filled / len(required)))
    service = str(ctx.get("service") or "").strip()
    category = service if service in BUSINESS_CATEGORIES else None
    questions = [f"Le formulaire n'indique pas : {label}." for label in missing]
    if category is None:
        questions.append("Choisissez une catégorie Business parmi la liste déjà prévue. Le service indiqué n'en est pas une.")
    date = DATE_RE.search(str(ctx.get("message") or ""))
    return {
        "completeness": completeness,
        "questions": questions,
        "category": category,
        "urgency": date.group(0) if date else None,
    }


def sales_draft(conn, inst: Instance) -> dict:
    ctx = inst.context
    org = str(ctx.get("organization") or "").strip() or "non indiquée sur le formulaire"
    text = (
        "Brouillon. Mode démo déterministe : aucun modèle externe n'a rédigé ce texte. Aucun prix.\n"
        f"Nom indiqué : {ctx.get('full_name') or 'non indiqué'}.\n"
        f"Adresse indiquée : {ctx.get('email') or 'non indiquée'}.\n"
        f"Organisation indiquée : {org}.\n"
        f"Service indiqué : {ctx.get('service') or 'non indiqué'}.\n"
        f"Langues indiquées : {ctx.get('languages') or 'non indiquées'}.\n"
        f"Message : {ctx.get('message') or 'non indiqué'}.\n"
        f"{ctx.get('research_note') or ''}"
    )
    assert_no_invention(text, _source(ctx))
    new_id = _ids()
    conn.execute(
        """INSERT INTO flow_proposals (instance_id, category, draft_text, questions_json, completeness)
           VALUES (%s,%s,%s,%s::jsonb,%s)
           ON CONFLICT (instance_id) DO UPDATE
             SET category=EXCLUDED.category, draft_text=EXCLUDED.draft_text,
                 questions_json=EXCLUDED.questions_json, completeness=EXCLUDED.completeness, updated_at=now()""",
        (inst.id, ctx.get("category"), text, json.dumps(ctx.get("questions") or []), int(ctx.get("completeness") or 0)),
    )
    return {"draft_text": text, "proposal_id": new_id("prp")}


def sales_record_send(conn, inst: Instance) -> dict:
    from .mailer import mailer_from_env
    email = str(inst.context.get("email") or "").strip()
    draft = str(inst.context.get("draft_text") or "")
    if not email or "@" not in email:
        raise FlowError(409, "RECIPIENT_REQUIRED", "La demande n'a pas d'adresse à qui écrire.")
    if not inst.context.get("finance_approved_by"):
        raise FlowError(409, "FINANCE_APPROVAL_REQUIRED", "La comptabilité doit approuver le montant avant l'envoi.")
    assert_no_invention(draft, _source(inst.context))
    subject = "Votre demande SOLOB"
    try:
        mailer = mailer_from_env()
        status = mailer.send(email, subject, draft)
    except RuntimeError:
        status = "held"
        draft_stored = "Envoi retenu. Aucun message n'est parti."
    else:
        draft_stored = draft if status == "logged" else "Message remis au transport. Le texte n'est pas recopié ici."
    new_id = _ids()
    conn.execute(
        """INSERT INTO flow_outbox (id, to_email, subject, body, status, sent_at)
           VALUES (%s,%s,%s,%s,%s, CASE WHEN %s='held' THEN NULL ELSE now() END)""",
        (new_id("out"), email, subject, draft_stored, status, status),
    )
    for kind, days in (("relance_j3", 3), ("relance_j7", 7)):
        conn.execute(
            """INSERT INTO flow_timers (id, instance_id, kind, wake_at, payload)
               VALUES (%s,%s,%s, now() + make_interval(days => %s), %s)""",
            (new_id("tmr"), inst.id, kind, days, Json({"status": "held", "note": "Relance non envoyée."})),
        )
        conn.execute(
            """INSERT INTO flow_outbox (id, to_email, subject, body, status)
               VALUES (%s,%s,%s,%s,'held')""",
            (new_id("out"), email, f"Relance {kind}", "Relance non envoyée. Elle reprend le brouillon déjà approuvé, sans prix ajouté."),
        )
    conn.execute(
        "UPDATE flow_proposals SET sent_at=now(), updated_at=now() WHERE instance_id=%s",
        (inst.id,),
    )
    return {"sent_status": status}


def sales_close_lost(conn, inst: Instance) -> dict:
    reason = (inst.context.get("decision_reason") or "").strip() or "Dossier non retenu."
    conn.execute(
        """UPDATE flow_proposals SET outcome='lost', outcome_reason=%s, updated_at=now() WHERE instance_id=%s""",
        (reason, inst.id),
    )
    return {"outcome": "lost"}


def sales_create_project(conn, inst: Instance) -> dict:
    from .handlers import _audit, new_id
    category = inst.context.get("category")
    if category not in BUSINESS_CATEGORIES:
        raise FlowError(409, "CATEGORY_REQUIRED", "La catégorie doit être l'une de celles déjà prévues.")
    amount = inst.context.get("amount_cents")
    finance_id = inst.context.get("finance_approved_by")
    actor = inst.context.get("outcome_by") or finance_id
    if amount is None or not finance_id or not actor:
        raise FlowError(409, "FINANCE_APPROVAL_REQUIRED", "Le projet n'est créé qu'après le montant approuvé.")
    amount = int(amount)
    org_name = str(inst.context.get("organization") or "").strip() or "Non indiqué sur le formulaire"
    org_id = new_id("org")
    conn.execute(
        """INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
           VALUES (%s,%s,%s,'BJ','business',%s,'USD', FALSE)""",
        (org_id, actor, org_name[:180], inst.context.get("email") or "non-indique@example.invalid"),
    )
    pid = new_id("prj")
    title = (str(inst.context.get("message") or "Demande")[:80] or "Demande")
    conn.execute(
        """INSERT INTO business_projects
           (id, organization_id, client_user_id, title, service_mode, service_category, status, description,
            deliverables_spec, acceptance_criteria, target_languages_json, budget_amount_cents, estimated_cost_cents, currency)
           VALUES (%s,%s,%s,%s,'MANAGED_PROJECT',%s,'SUBMITTED',%s,%s,%s,%s::jsonb,%s,%s,'USD')""",
        (
            pid, org_id, actor, title, category,
            "Projet ouvert depuis une demande dont les champs ont été saisis. Aucun client n'est ajouté au-delà du formulaire.",
            "Selon le message de la demande.",
            "Selon le message de la demande.",
            json.dumps([inst.context.get("languages") or ""]),
            amount, amount,
        ),
    )
    conn.execute(
        """UPDATE flow_proposals SET outcome='won', outcome_reason=%s, project_id=%s, category=%s, updated_at=now()
           WHERE instance_id=%s""",
        (inst.context.get("decision_reason"), pid, category, inst.id),
    )
    _audit(conn, actor, "finance", "SALES_PROJECT_CREATED", "PROJECT", pid, "SUCCESS",
           {"category": category, "currency": "USD", "amountMinor": amount, "financeApprovedBy": finance_id})
    return {"project_id": pid, "currency": "USD", "amount_cents": amount}
