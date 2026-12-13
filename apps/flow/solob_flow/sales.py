"""SOLOB Business sales. Rules score the form. The draft uses only the dossier. No price is invented."""
from __future__ import annotations
import json
import os
import re

from psycopg.types.json import Json

from .engine import BUSINESS_CATEGORIES, Instance
from .errors import FlowError

MONEY = ("FCFA", "XOF", "€", "$", "USD")
DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
URL_RE = re.compile(r"https?://[^\s<>]+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
VOLUME_RE = re.compile(r"(?i)\b(?:volume|heures?|mots|fichiers)\b")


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
        ctx.get("country") or "",
        ctx.get("volume_text") or "",
        " ".join(ctx.get("cited_sources") or []),
        ctx.get("research_note") or "",
    ]
    return "\n".join(str(p) for p in parts)


def assert_no_invention(text: str, source: str) -> None:
    for token in MONEY:
        if token in text and token not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite une devise ou un montant absent du dossier.")
    for email in EMAIL_RE.findall(text):
        if email not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite une adresse absente du dossier.")
    for url in URL_RE.findall(text):
        if url not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite une adresse web absente du dossier.")


def _cited_sources(message: str) -> list[str]:
    return URL_RE.findall(message or "")


def _research_note(message: str) -> str:
    urls = _cited_sources(message)
    if not urls:
        return "Aucune source publique n'a été fournie. Aucune fiche entreprise n'est rédigée."
    listed = ", ".join(urls)
    return f"Sources indiquées dans la demande, sans recopie de leur contenu : {listed}"


def sales_intake(conn, inst: Instance) -> dict:
    row = conn.execute("SELECT * FROM public_inquiries WHERE id=%s AND kind='quote'", (inst.subject_id,)).fetchone()
    if not row:
        raise FlowError(404, "INQUIRY_NOT_FOUND", "Demande de devis introuvable.")
    message = row["message"] or ""
    out = {
        "full_name": row["full_name"],
        "email": row["email"],
        "organization": row["organization"] or "",
        "service": row["service"] or "",
        "languages": row["languages"] or "",
        "message": message,
        "country": row.get("country") or "",
        "volume_text": row.get("volume_text") or "",
        "origin": row.get("origin") or "quote",
        "cited_sources": _cited_sources(message),
        "research_note": _research_note(message),
    }
    _crm(conn, inst, "recu", _origin_summary(out["origin"]), out)
    return out


def _origin_summary(origin: str) -> str:
    if origin == "contact":
        return "Demande reçue depuis le formulaire de contact."
    if origin == "closer":
        return "Prospect ajouté par SOLOB+ Closer."
    return "Demande de devis reçue."


def sales_qualify(conn, inst: Instance) -> dict:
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
    urgency = date.group(0) if date else None
    volume = str(ctx.get("volume_text") or "").strip()
    message = str(ctx.get("message") or "")
    if not volume and VOLUME_RE.search(message) and re.search(r"\d", message):
        volume = "indiqué dans le message"
    country = str(ctx.get("country") or "").strip()
    checks = [
        ("langues", bool(str(ctx.get("languages") or "").strip()), "Les langues demandées sont indiquées.", "Les langues demandées ne sont pas indiquées."),
        ("service", category is not None, "Le service est une catégorie déjà prévue.", "Le service indiqué n'est pas une catégorie déjà prévue."),
        ("volume", bool(volume), "Un volume est déclaré dans la demande.", "Aucun volume n'est déclaré. Aucun minimum n'est configuré."),
        ("délai", urgency is not None, "Un délai au format AAAA-MM-JJ est indiqué.", "Aucun délai au format AAAA-MM-JJ n'est indiqué."),
        ("pays", bool(country), "Le pays est indiqué sur la demande.", "Le pays n'est pas indiqué. Aucun pays par défaut n'est configuré."),
    ]
    score = int(round(100 * sum(1 for _, ok, _, _ in checks if ok) / len(checks)))
    reasons = [yes if ok else no for _, ok, yes, no in checks]
    _crm(conn, inst, "qualifie", "Qualification : " + "; ".join(reasons))
    return {
        "completeness": completeness,
        "questions": questions,
        "category": category,
        "urgency": urgency,
        "volume_declared": volume,
        "qualification_score": score,
        "qualification_reasons": reasons,
    }


def sales_draft(conn, inst: Instance) -> dict:
    from .redaction import draft
    ctx = inst.context
    text, provider = draft(ctx, _source(ctx))
    conn.execute(
        "INSERT INTO ai_calls (provider, model) VALUES (%s,%s)",
        (provider, os.environ.get("VULTR_INFERENCE_MODEL") or ""),
    )
    new_id = _ids()
    conn.execute(
        """INSERT INTO flow_proposals (instance_id, category, draft_text, questions_json, completeness)
           VALUES (%s,%s,%s,%s::jsonb,%s)
           ON CONFLICT (instance_id) DO UPDATE
             SET category=EXCLUDED.category, draft_text=EXCLUDED.draft_text,
                 questions_json=EXCLUDED.questions_json, completeness=EXCLUDED.completeness, updated_at=now()""",
        (inst.id, ctx.get("category"), text, json.dumps(ctx.get("questions") or []), int(ctx.get("completeness") or 0)),
    )
    _crm(conn, inst, "brouillon", "Brouillon rédigé à partir des faits du dossier.")
    return {"draft_text": text, "draft_provider": provider, "proposal_id": new_id("prp")}


def sales_record_send(conn, inst: Instance) -> dict:
    from .mailer import mailer_from_env
    email = str(inst.context.get("email") or "").strip()
    draft = str(inst.context.get("draft_text") or "")
    if not email or "@" not in email:
        raise FlowError(409, "RECIPIENT_REQUIRED", "La demande n'a pas d'adresse à qui écrire.")
    if not inst.context.get("finance_approved_by"):
        raise FlowError(409, "FINANCE_APPROVAL_REQUIRED", "La comptabilité doit approuver le montant avant l'envoi.")
    source = _source(inst.context)
    assert_no_invention(draft, source)
    from .redaction import assert_grounded
    assert_grounded(draft, source)
    subject = "Votre demande SOLOB"
    try:
        mailer = mailer_from_env()
        status = mailer.send(email, subject, draft)
    except RuntimeError:
        status = "held"
        draft_stored = "Envoi retenu. Aucun message n'est parti."
    else:
        if status == "logged":
            draft_stored = draft
        elif status == "simulated":
            draft_stored = "Envoi simulé. Aucun message n'est parti."
        else:
            draft_stored = "Message remis au transport. Le texte n'est pas recopié ici."
    new_id = _ids()
    conn.execute(
        """INSERT INTO outbox (id, to_email, subject, body, status, sent_at)
           VALUES (%s,%s,%s,%s,%s, CASE WHEN %s IN ('held', 'simulated') THEN NULL ELSE now() END)""",
        (new_id("out"), email, subject, draft_stored, status, status),
    )
    for kind, days in (("relance_j3", 3), ("relance_j7", 7)):
        conn.execute(
            """INSERT INTO timers (id, instance_id, kind, wake_at, payload)
               VALUES (%s,%s,%s, now() + make_interval(days => %s), %s)""",
            (new_id("tmr"), inst.id, kind, days, Json({"status": "held", "note": "Relance non envoyée."})),
        )
        conn.execute(
            """INSERT INTO outbox (id, to_email, subject, body, status)
               VALUES (%s,%s,%s,%s,'held')""",
            (new_id("out"), email, f"Relance {kind}", "Relance non envoyée. Elle reprend le brouillon déjà approuvé, sans prix ajouté."),
        )
    conn.execute(
        "UPDATE flow_proposals SET sent_at=now(), updated_at=now() WHERE instance_id=%s",
        (inst.id,),
    )
    _crm(conn, inst, "envoye", "Envoi enregistré. Les relances J+3 et J+7 restent retenues.")
    return {"sent_status": status}


def sales_close_lost(conn, inst: Instance) -> dict:
    reason = (inst.context.get("decision_reason") or "").strip() or "Dossier non retenu."
    conn.execute(
        """UPDATE flow_proposals SET outcome='lost', outcome_reason=%s, updated_at=now() WHERE instance_id=%s""",
        (reason, inst.id),
    )
    _crm(conn, inst, "perdu", "Dossier perdu. " + reason)
    return {"outcome": "lost"}


def sales_create_project(conn, inst: Instance) -> dict:
    from .handlers import _audit, new_id
    category = inst.context.get("category")
    if category not in BUSINESS_CATEGORIES:
        raise FlowError(409, "CATEGORY_REQUIRED", "La catégorie doit être l'une de celles déjà prévues.")
    amount = inst.context.get("amount_minor")
    finance_id = inst.context.get("finance_approved_by")
    actor = inst.context.get("outcome_by") or finance_id
    if amount is None or not finance_id or not actor:
        raise FlowError(409, "FINANCE_APPROVAL_REQUIRED", "Le projet n'est créé qu'après le montant approuvé.")
    amount = int(amount)
    org_name = str(inst.context.get("organization") or "").strip() or "Non indiqué sur le formulaire"
    country = str(inst.context.get("country") or "").strip() or "non-indique"
    org_id = new_id("org")
    conn.execute(
        """INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
           VALUES (%s,%s,%s,%s,'business',%s,'USD', FALSE)""",
        (org_id, actor, org_name[:180], country[:80], inst.context.get("email") or "non-indique@example.invalid"),
    )
    from .org import bind_org
    bind_org(conn, inst.id, org_id)
    pid = new_id("prj")
    title = (str(inst.context.get("message") or "Demande")[:80] or "Demande")
    conn.execute(
        """INSERT INTO business_projects
           (id, organization_id, client_user_id, title, service_mode, service_category, status, description,
            deliverables_spec, acceptance_criteria, target_languages_json, amount_minor, estimated_amount_minor, currency)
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
    _crm(conn, inst, "gagne", "Projet ouvert depuis la demande, après approbation du montant.")
    return {"project_id": pid, "currency": "USD", "amount_minor": amount}


def _crm(conn, inst: Instance, stage: str, summary: str, extra: dict | None = None) -> None:
    """Create or update the account, contact and opportunity from the form. Activities are appended."""
    ctx = {**inst.context, **(extra or {})}
    email = str(ctx.get("email") or "").strip().lower()
    name = str(ctx.get("full_name") or "").strip() or "Non indiqué"
    if not email:
        return
    account_name = str(ctx.get("organization") or "").strip() or "Non indiqué sur le formulaire"
    country = str(ctx.get("country") or "").strip()
    found = conn.execute(
        """SELECT a.id AS account_id, c.id AS contact_id
           FROM crm_contacts c JOIN crm_accounts a ON a.id=c.account_id
           WHERE lower(c.email)=%s
           ORDER BY c.created_at LIMIT 1""",
        (email,),
    ).fetchone()
    new_id = _ids()
    if found:
        account_id = found["account_id"]
        contact_id = found["contact_id"]
    else:
        account_id = new_id("acc")
        contact_id = new_id("ctc")
        conn.execute(
            "INSERT INTO crm_accounts (id, name, country) VALUES (%s,%s,%s)",
            (account_id, account_name[:180], country[:80]),
        )
        conn.execute(
            "INSERT INTO crm_contacts (id, account_id, full_name, email) VALUES (%s,%s,%s,%s)",
            (contact_id, account_id, name[:120], email),
        )
    title = (str(ctx.get("message") or "Demande")[:80] or "Demande")
    opp = conn.execute("SELECT id FROM crm_opportunities WHERE instance_id=%s", (inst.id,)).fetchone()
    if opp:
        opp_id = opp["id"]
        conn.execute(
            "UPDATE crm_opportunities SET stage=%s, updated_at=now() WHERE id=%s",
            (stage, opp_id),
        )
    else:
        opp_id = new_id("opp")
        conn.execute(
            """INSERT INTO crm_opportunities (id, account_id, contact_id, instance_id, title, stage)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (opp_id, account_id, contact_id, inst.id, title, stage),
        )
    conn.execute(
        "INSERT INTO crm_activities (id, opportunity_id, kind, summary) VALUES (%s,%s,%s,%s)",
        (new_id("act"), opp_id, stage, summary[:500]),
    )
