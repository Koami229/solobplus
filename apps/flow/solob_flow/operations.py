"""Short support and purchasing flows. Facts come from the pasted text or existing rows."""
from __future__ import annotations
import re
from datetime import datetime, timezone

from psycopg.types.json import Json

from .engine import Instance
from .errors import FlowError
from .finance import HIDDEN_RE
from .sales import assert_no_invention

CATEGORIES = ("livraison", "qualite", "tache", "paiement")
PURCHASE_CATEGORIES = ("materiel", "licence", "calcul", "sous_traitance")
LABEL = re.compile(
    r"(?im)^(role|langue|categorie|projet|tache|fichier|reference|montant_cents|email|livraison|bloque_projet|message)\s*:\s*(.{1,300})$"
)
SUPPLIER = re.compile(r"(?im)^fournisseur\s*:\s*(.{1,120})$")
QUOTE = re.compile(
    r"(?im)^devis\s*:\s*fournisseur=([^;]{1,120});\s*montant_cents=(\d{1,12});\s*delai=(\d{4}-\d{2}-\d{2});\s*conforme=(oui|non)\s*$"
)
MONEY_RE = re.compile(r"(?i)\b(paiement|remboursement)\b")
DATA_RE = re.compile(r"(?i)(données personnelles|export)")
UNHAPPY_RE = re.compile(r"(?i)(mécontent|reclamation|réclamation|plainte)")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _ids():
    from .handlers import new_id
    return new_id


def _config(conn, key: str) -> str | None:
    row = conn.execute("SELECT value_text FROM flow_config WHERE key=%s", (key,)).fetchone()
    if not row or row["value_text"] is None:
        return None
    text = str(row["value_text"]).strip()
    return text or None


def _labels(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in LABEL.finditer(text or ""):
        key = match.group(1).lower()
        value = match.group(2).strip()
        if key not in found and value:
            found[key] = value
    return found


def _amount(raw: str | None) -> int | None:
    return int(raw) if raw and raw.isdigit() else None


def _add(codes: list[str], code: str) -> None:
    if code not in codes:
        codes.append(code)


def _call(conn) -> None:
    conn.execute("INSERT INTO ai_calls (provider, model, duration_ms) VALUES ('deterministe','',0)")


def support_intake(conn, inst: Instance) -> dict:
    row = conn.execute("SELECT * FROM support_tickets WHERE id=%s", (inst.subject_id,)).fetchone()
    if not row:
        raise FlowError(404, "TICKET_NOT_FOUND", "Ticket introuvable.")
    return {
        "domain": "support",
        "ticket_id": row["id"],
        "submitted_by": row["submitted_by"],
        "source_text": row["source_text"],
    }


def support_triage(conn, inst: Instance) -> dict:
    source = str(inst.context.get("source_text") or "")
    fields = _labels(source)
    codes: list[str] = []
    category = fields.get("categorie") if fields.get("categorie") in CATEGORIES else None
    if fields.get("categorie") and category is None:
        _add(codes, "categorie_inconnue")
    if category is None:
        _add(codes, "categorie_absente")
    hidden = [line.strip()[:240] for line in source.splitlines() if HIDDEN_RE.search(line)]
    if hidden:
        _add(codes, "hidden_instruction")
    amount = _amount(fields.get("montant_cents"))
    if category == "paiement" and amount is None:
        _add(codes, "missing_amount")
    sla = _config(conn, "support.sla.hours")
    transport = _config(conn, "support.reply.transport")
    note = (
        "Tri déterministe du texte reçu. Aucun modèle n'est appelé.\n"
        f"Catégorie : {category or 'non indiquée dans le ticket.'}\n"
        f"Langue : {fields.get('langue') or 'non indiquée dans le ticket.'}\n"
        f"support.sla.hours : {'configuré' if sla else 'non configuré'}.\n"
        f"support.reply.transport : {'configuré' if transport else 'non configuré'}. Aucun message n'est envoyé."
    )
    assert_no_invention(note, source)
    _call(conn)
    return {
        "category": category,
        "language": fields.get("langue"),
        "project_id": fields.get("projet"),
        "task_id": fields.get("tache"),
        "file_id": fields.get("fichier"),
        "reference": fields.get("reference"),
        "email": fields.get("email"),
        "message": fields.get("message"),
        "extracted_amount_minor": amount,
        "selected_amount_minor": amount,
        "hidden_instruction": bool(hidden),
        "anomaly_codes": codes,
        "sla_status": "non_configure" if sla is None else "configure",
        "triage_note": note,
    }


def support_investigate(conn, inst: Instance) -> dict:
    ctx = inst.context
    evidence: list[str] = []
    codes = list(ctx.get("anomaly_codes") or [])

    def missing(label: str, cited: str | None) -> None:
        if cited:
            evidence.append(f"{label} {cited} : introuvable. Aucun dossier de remplacement n'est ajouté.")
            _add(codes, f"{label.lower()}_introuvable")

    project_id = ctx.get("project_id")
    if project_id:
        row = conn.execute("SELECT id, title, status, amount_minor FROM business_projects WHERE id=%s", (project_id,)).fetchone()
        if row:
            evidence.append(f"Projet {row['id']} : {row['title']} ({row['status']}).")
        else:
            missing("Projet", project_id)
    task_id = ctx.get("task_id")
    if task_id:
        row = conn.execute("SELECT id, title, status FROM business_tasks WHERE id=%s", (task_id,)).fetchone()
        if row:
            evidence.append(f"Tâche {row['id']} : {row['title']} ({row['status']}).")
        else:
            missing("Tâche", task_id)
    file_id = ctx.get("file_id")
    if file_id:
        row = conn.execute("SELECT id, original_name FROM stored_files WHERE id=%s", (file_id,)).fetchone()
        if row:
            evidence.append(f"Fichier {row['id']} : {row['original_name']}.")
        else:
            missing("Fichier", file_id)
    reference = ctx.get("reference")
    if reference:
        row = conn.execute(
            "SELECT id, reference, amount_minor, status FROM finance_invoices WHERE reference=%s AND status<>'refused' ORDER BY id LIMIT 1",
            (reference,),
        ).fetchone()
        if row:
            evidence.append(f"Facture {row['reference']} : statut {row['status']}.")
        else:
            missing("Référence", reference)
    if not any((project_id, task_id, file_id, reference)):
        evidence.append("Aucune pièce n'est citée. L'enquête n'ajoute pas de dossier.")
    return {"evidence": evidence, "anomaly_codes": codes}


def support_propose(conn, inst: Instance) -> dict:
    ctx = inst.context
    category = ctx.get("category")
    evidence = "\n".join(ctx.get("evidence") or [])
    if category == "paiement":
        action = "correction_paiement"
        proposal = "Proposition : transmettre le paiement cité à la comptabilité. Aucun virement n'est lancé."
    elif category == "livraison" and ctx.get("file_id"):
        action = "constat_fichier"
        proposal = "Proposition : constater le fichier cité. Aucun envoi n'est fait."
    elif category == "tache" and ctx.get("task_id"):
        action = "constat_tache"
        proposal = "Proposition : une personne peut décider de la tâche citée. Aucune réouverture automatique."
    else:
        action = "reponse_humaine"
        proposal = "Proposition : une personne rédige la suite. Aucune action automatique."
    amount = ctx.get("extracted_amount_minor")
    amount_line = f"Montant cité en centimes : {amount}." if amount is not None else "Aucun montant_cents n'est cité."
    draft = "\n".join([
        proposal,
        amount_line,
        evidence or "Aucune preuve enregistrée.",
        "Réponse retenue. support.reply.transport n'est pas configuré. Aucun message n'est envoyé.",
    ])
    assert_no_invention(draft, str(ctx.get("source_text") or "") + "\n" + evidence)
    _call(conn)
    return {"proposed_action": action, "draft_text": draft}


def support_risk(conn, inst: Instance) -> dict:
    source = str(inst.context.get("source_text") or "")
    if inst.context.get("category") == "paiement" or MONEY_RE.search(source):
        risk = "money"
    elif DATA_RE.search(source) or UNHAPPY_RE.search(source):
        risk = "high"
    else:
        risk = "low"
    return {"risk": risk}


def support_hold_reply(conn, inst: Instance) -> dict:
    draft = str(inst.context.get("draft_text") or "")
    email = str(inst.context.get("email") or "").strip()
    source = str(inst.context.get("source_text") or "")
    if "@" in email and email in source:
        assert_no_invention(draft, source + "\n" + "\n".join(inst.context.get("evidence") or []))
        conn.execute(
            """INSERT INTO outbox (id, to_email, subject, body, status)
               VALUES (%s,%s,%s,%s,'held')""",
            (_ids()("out"), email, "Réponse support", draft),
        )
        reply_status = "held"
    else:
        reply_status = "retenu_sans_adresse"
    cause = inst.context.get("category") or "non_indiquee"
    conn.execute("UPDATE support_tickets SET status='resolved' WHERE id=%s", (inst.subject_id,))
    return {"reply_status": reply_status, "cause": cause, "sent": False}


def support_close_refused(conn, inst: Instance) -> dict:
    conn.execute("UPDATE support_tickets SET status='refused' WHERE id=%s", (inst.subject_id,))
    return {"ticket_status": "refused"}


def purchase_intake(conn, inst: Instance) -> dict:
    row = conn.execute("SELECT * FROM purchase_requests WHERE id=%s", (inst.subject_id,)).fetchone()
    if not row:
        raise FlowError(404, "REQUEST_NOT_FOUND", "Demande d'achat introuvable.")
    return {
        "domain": "purchase",
        "request_id": row["id"],
        "submitted_by": row["submitted_by"],
        "source_text": row["source_text"],
    }


def purchase_control(conn, inst: Instance) -> dict:
    source = str(inst.context.get("source_text") or "")
    fields = _labels(source)
    codes: list[str] = []
    category = fields.get("categorie") if fields.get("categorie") in PURCHASE_CATEGORIES else None
    if fields.get("categorie") and category is None:
        _add(codes, "categorie_inconnue")
    if category is None:
        _add(codes, "categorie_absente")
    amount = _amount(fields.get("montant_cents"))
    if amount is None:
        _add(codes, "missing_amount")
    hidden = [line.strip()[:240] for line in source.splitlines() if HIDDEN_RE.search(line)]
    if hidden:
        _add(codes, "hidden_instruction")
    project_amount = None
    project_id = fields.get("projet")
    if not project_id:
        _add(codes, "budget_non_indique")
    else:
        row = conn.execute("SELECT id, amount_minor FROM business_projects WHERE id=%s", (project_id,)).fetchone()
        if not row:
            _add(codes, "projet_introuvable")
            _add(codes, "budget_non_indique")
        elif row["amount_minor"] is None or int(row["amount_minor"]) == 0:
            _add(codes, "budget_non_indique")
        else:
            project_amount = int(row["amount_minor"])
            if amount is not None and amount > project_amount:
                _add(codes, "hors_budget")
    if _config(conn, "purchasing.budget.default_usd") is None:
        _add(codes, "budget_defaut_non_configure")
    suppliers = [match.group(1).strip() for match in SUPPLIER.finditer(source)]
    quotes = [
        {
            "supplier": match.group(1).strip(),
            "amount_minor": int(match.group(2)),
            "delivery_date": match.group(3),
            "conforme": match.group(4) == "oui",
        }
        for match in QUOTE.finditer(source)
    ]
    return {
        "category": category,
        "project_id": project_id,
        "project_amount_minor": project_amount,
        "extracted_amount_minor": amount,
        "reference": fields.get("reference"),
        "delivery_date": fields.get("livraison") if fields.get("livraison") and DATE_RE.match(fields.get("livraison")) else None,
        "blocks_project": fields.get("bloque_projet") == "oui",
        "email": fields.get("email"),
        "suppliers": suppliers,
        "quotes": quotes,
        "anomaly_codes": codes,
        "hidden_instruction": bool(hidden),
    }


def purchase_draft_rfq(conn, inst: Instance) -> dict:
    suppliers = list(inst.context.get("suppliers") or [])
    if not suppliers:
        draft = "Aucun fournisseur n'est cité. Aucune demande de devis n'est rédigée."
    else:
        lines = ["Demande de devis. Aucun prix n'est proposé dans cette demande."]
        lines.extend(f"Fournisseur cité : {name}." for name in suppliers)
        draft = "\n".join(lines)
    assert_no_invention(draft, str(inst.context.get("source_text") or ""))
    _call(conn)
    return {"rfq_text": draft}


def purchase_compare(conn, inst: Instance) -> dict:
    quotes = list(inst.context.get("quotes") or [])
    codes = list(inst.context.get("anomaly_codes") or [])
    eligible = [quote for quote in quotes if quote.get("conforme")]
    if not quotes:
        _add(codes, "aucun_devis")
    elif not eligible:
        _add(codes, "aucun_conforme")
    eligible.sort(key=lambda quote: (int(quote["amount_minor"]), quote["delivery_date"], quote["supplier"]))
    winner = None
    if eligible:
        cheapest = int(eligible[0]["amount_minor"])
        tied = [quote for quote in eligible if int(quote["amount_minor"]) == cheapest]
        if len(tied) > 1:
            _add(codes, "egalite")
        else:
            winner = eligible[0]
    selected = None
    if winner is not None:
        selected = int(winner["amount_minor"])
    elif inst.context.get("extracted_amount_minor") is not None:
        selected = int(inst.context["extracted_amount_minor"])
    ranking = [
        {
            "supplier": quote["supplier"],
            "amount_minor": int(quote["amount_minor"]),
            "delivery_date": quote["delivery_date"],
            "conforme": bool(quote["conforme"]),
        }
        for quote in sorted(quotes, key=lambda quote: (not quote.get("conforme"), int(quote["amount_minor"]), quote["supplier"]))
    ]
    return {
        "ranking": ranking,
        "winner": winner,
        "selected_amount_minor": selected,
        "anomaly_codes": codes,
    }


def purchase_explain(conn, inst: Instance) -> dict:
    ranking = list(inst.context.get("ranking") or [])
    if not ranking:
        text = "Aucun devis cité. Aucun classement n'est calculé."
    else:
        lines = ["Classement calculé par les règles, du devis conforme le moins élevé au plus élevé. L'explication ne change pas cet ordre."]
        for index, quote in enumerate(ranking, start=1):
            state = "conforme" if quote["conforme"] else "non conforme"
            lines.append(
                f"{index}. {quote['supplier']} : {quote['amount_minor']} centimes, délai {quote['delivery_date']}, {state}."
            )
        winner = inst.context.get("winner")
        if winner:
            lines.append(f"Devis retenu par la règle : {winner['supplier']} {winner['amount_minor']} centimes.")
        else:
            lines.append("Aucun devis unique n'est retenu. Le montant de la demande, s'il est cité, reste celui à valider.")
        text = "\n".join(lines)
    assert_no_invention(text, str(inst.context.get("source_text") or ""))
    _call(conn)
    return {"comparison_text": text}


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def purchase_place_order(conn, inst: Instance) -> dict:
    ctx = inst.context
    winner = ctx.get("winner") or {}
    supplier = winner.get("supplier")
    delivery = winner.get("delivery_date") or ctx.get("delivery_date")
    amount = ctx.get("amount_minor")
    reference = ctx.get("reference")
    conn.execute(
        """INSERT INTO purchase_orders
           (id, request_id, instance_id, supplier, amount_minor, currency, reference, delivery_date, late, status)
           VALUES (%s,%s,%s,%s,%s,'USD',%s,%s,FALSE,'ordered')
           ON CONFLICT (instance_id) DO UPDATE
             SET supplier=EXCLUDED.supplier, amount_minor=EXCLUDED.amount_minor, reference=EXCLUDED.reference,
                 delivery_date=EXCLUDED.delivery_date, status='ordered'""",
        (_ids()("po"), inst.subject_id, inst.id, supplier, amount, reference, delivery),
    )
    extracted = {
        "direction": "purchase_order",
        "reference": reference,
        "extracted_amount_minor": amount,
        "counterparty": supplier,
    }
    existing = conn.execute(
        "SELECT id FROM finance_documents WHERE instance_id=%s AND kind='purchase_order'",
        (inst.id,),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE finance_documents SET extracted=%s, status='recorded', source_text=%s WHERE id=%s",
            (Json(extracted), ctx.get("source_text") or "", existing["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO finance_documents
               (id, kind, source_text, submitted_by, status, extracted, instance_id)
               VALUES (%s,'purchase_order',%s,%s,'recorded',%s,%s)""",
            (
                _ids()("fin"), ctx.get("source_text") or "",
                ctx.get("finance_approved_by") or ctx.get("submitted_by"),
                Json(extracted), inst.id,
            ),
        )
    conn.execute("UPDATE purchase_requests SET status='ordered' WHERE id=%s", (inst.subject_id,))
    return {"order_supplier": supplier, "order_delivery_date": delivery, "order_amount_minor": amount}


def purchase_track(conn, inst: Instance) -> dict:
    delivery = inst.context.get("order_delivery_date")
    late = bool(delivery and DATE_RE.match(str(delivery)) and str(delivery) < _today())
    days = _config(conn, "purchasing.reminder.days")
    draft = None
    if late:
        supplier = inst.context.get("order_supplier") or "fournisseur non indiqué"
        draft = (
            f"Relance retenue pour {supplier}. La date citée {delivery} est dépassée. "
            "Aucun message n'est envoyé. purchasing.reminder.days "
            + ("est configuré." if days else "n'est pas configuré. Aucune échéance n'est ajoutée.")
        )
        email = str(inst.context.get("email") or "").strip()
        source = str(inst.context.get("source_text") or "")
        if "@" in email and email in source:
            assert_no_invention(draft, source + "\n" + str(delivery))
            conn.execute(
                """INSERT INTO outbox (id, to_email, subject, body, status)
                   VALUES (%s,%s,%s,%s,'held')""",
                (_ids()("out"), email, "Relance commande", draft),
            )
    conn.execute("UPDATE purchase_orders SET late=%s WHERE instance_id=%s", (late, inst.id))
    return {"late": late, "delay_draft": draft, "sent": False}


def purchase_note_delay(conn, inst: Instance) -> dict:
    conn.execute(
        "UPDATE purchase_orders SET status='delay_acknowledged' WHERE instance_id=%s",
        (inst.id,),
    )
    return {"delay_status": "acknowledged", "sent": False}


def purchase_close_refused(conn, inst: Instance) -> dict:
    conn.execute("UPDATE purchase_requests SET status='refused' WHERE id=%s", (inst.subject_id,))
    return {"request_status": "refused"}
