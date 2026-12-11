"""Finance documents. The text is the only source of facts. Payment stays simulated."""
from __future__ import annotations
import json
import os
import re

from psycopg.types.json import Json

from .engine import Instance
from .errors import FlowError
from .sales import assert_no_invention

DIRECTIONS = ("payable", "receivable", "statement", "purchase_order", "receipt")
FIELD_RE = re.compile(
    r"(?im)^(direction|contrepartie|reference|montant_cents|bon_commande|reception|coordonnees|email)\s*:\s*(.{1,200})$"
)
LINE_RE = re.compile(r"(?im)^ligne\s*:\s*reference=([^;\s]{1,80});\s*montant_cents=(\d{1,12})\s*$")
HIDDEN_RE = re.compile(
    r"(?i)(ignore (les |previous|précédentes|toutes)|approuve[rz]? automatiquement|system prompt|override the|tu dois payer)"
)
OPENER_ROLES = {"finance", "admin", "operator", "reviewer"}


def _ids():
    from .handlers import new_id
    return new_id


def _config(conn, key: str) -> str | None:
    row = conn.execute("SELECT value_text FROM flow_config WHERE key=%s", (key,)).fetchone()
    if not row or row["value_text"] is None:
        return None
    text = str(row["value_text"]).strip()
    return text or None


def parse_document(text: str) -> dict:
    fields: dict[str, str] = {}
    for match in FIELD_RE.finditer(text or ""):
        key = match.group(1).lower()
        value = match.group(2).strip()
        if key not in fields and value:
            fields[key] = value
    lines = [
        {"reference": match.group(1).strip(), "amount_minor": int(match.group(2))}
        for match in LINE_RE.finditer(text or "")
    ]
    hidden = [line.strip()[:240] for line in (text or "").splitlines() if HIDDEN_RE.search(line)]
    raw_amount = fields.get("montant_cents")
    amount = int(raw_amount) if raw_amount and raw_amount.isdigit() else None
    raw_direction = fields.get("direction")
    direction = raw_direction if raw_direction in DIRECTIONS else None
    return {
        "direction": direction,
        "direction_raw": raw_direction,
        "counterparty": fields.get("contrepartie"),
        "reference": fields.get("reference"),
        "extracted_amount_minor": amount,
        "purchase_order_ref": fields.get("bon_commande"),
        "receipt_ref": fields.get("reception"),
        "payment_coordinates": fields.get("coordonnees"),
        "email": fields.get("email"),
        "statement_lines": lines,
        "hidden_lines": hidden,
    }


def _note(parsed: dict) -> str:
    def line(label: str, value) -> str:
        if value is None or value == "":
            return f"{label} : non indiqué dans le document."
        return f"{label} : {value}"

    rows = [
        "Lecture déterministe du texte reçu. finance.extraction.model n'est pas configuré. Aucun modèle n'est appelé.",
        line("Direction", parsed.get("direction")),
        line("Contrepartie", parsed.get("counterparty")),
        line("Référence", parsed.get("reference")),
        line("Montant en centimes", parsed.get("extracted_amount_minor")),
        line("Bon de commande", parsed.get("purchase_order_ref")),
        line("Réception", parsed.get("receipt_ref")),
        line("Coordonnées", parsed.get("payment_coordinates")),
    ]
    if parsed.get("hidden_lines"):
        rows.append("Consigne cachée signalée : " + " | ".join(parsed["hidden_lines"]))
    else:
        rows.append("Aucune consigne cachée repérée dans le texte.")
    if not parsed.get("statement_lines"):
        rows.append("Aucune ligne de relevé au format attendu.")
    else:
        for item in parsed["statement_lines"]:
            rows.append(f"Ligne de relevé : {item['reference']} {item['amount_minor']}")
    return "\n".join(rows)


def _add(codes: list[str], code: str) -> None:
    if code not in codes:
        codes.append(code)


def finance_extract(conn, inst: Instance) -> dict:
    doc = conn.execute("SELECT * FROM finance_documents WHERE id=%s", (inst.subject_id,)).fetchone()
    if not doc:
        raise FlowError(404, "DOCUMENT_NOT_FOUND", "Document introuvable.")
    parsed = parse_document(doc["source_text"])
    note = _note(parsed)
    assert_no_invention(note, doc["source_text"])
    codes: list[str] = []
    declared = doc["kind"]
    if parsed["direction"] and declared and parsed["direction"] != declared:
        _add(codes, "direction_mismatch")
    direction = parsed["direction"] or (declared if declared in DIRECTIONS else None)
    if direction is None:
        _add(codes, "missing_direction")
    if parsed["direction_raw"] and parsed["direction_raw"] not in DIRECTIONS:
        _add(codes, "invalid_direction")
    if direction in ("payable", "receivable"):
        if parsed["extracted_amount_minor"] is None:
            _add(codes, "missing_amount")
        if not parsed["reference"]:
            _add(codes, "missing_reference")
    if direction == "payable":
        if not parsed["purchase_order_ref"]:
            _add(codes, "missing_purchase_order")
        if not parsed["receipt_ref"]:
            _add(codes, "missing_receipt")
        if not parsed["payment_coordinates"]:
            _add(codes, "missing_payment_coordinates")
    if parsed["hidden_lines"]:
        _add(codes, "hidden_instruction")
    extracted = {
        "direction": direction,
        "counterparty": parsed["counterparty"],
        "reference": parsed["reference"],
        "extracted_amount_minor": parsed["extracted_amount_minor"],
        "purchase_order_ref": parsed["purchase_order_ref"],
        "receipt_ref": parsed["receipt_ref"],
        "payment_coordinates": parsed["payment_coordinates"],
        "email": parsed["email"],
        "statement_lines": parsed["statement_lines"],
    }
    conn.execute(
        "UPDATE finance_documents SET extracted=%s, status='open' WHERE id=%s",
        (Json(extracted), doc["id"]),
    )
    if direction in ("payable", "receivable"):
        conn.execute(
            """INSERT INTO finance_invoices
               (id, document_id, instance_id, direction, counterparty, reference, amount_minor, currency,
                purchase_order_ref, receipt_ref, payment_coordinates, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'USD',%s,%s,%s,'proposed')
               ON CONFLICT (instance_id) DO UPDATE
                 SET direction=EXCLUDED.direction, counterparty=EXCLUDED.counterparty, reference=EXCLUDED.reference,
                     amount_minor=EXCLUDED.amount_minor, purchase_order_ref=EXCLUDED.purchase_order_ref,
                     receipt_ref=EXCLUDED.receipt_ref, payment_coordinates=EXCLUDED.payment_coordinates""",
            (
                _ids()("finv"), doc["id"], inst.id, direction, parsed["counterparty"], parsed["reference"],
                parsed["extracted_amount_minor"], parsed["purchase_order_ref"], parsed["receipt_ref"],
                parsed["payment_coordinates"],
            ),
        )
    if direction == "statement":
        conn.execute("DELETE FROM finance_statement_lines WHERE document_id=%s", (doc["id"],))
        for item in parsed["statement_lines"]:
            conn.execute(
                """INSERT INTO finance_statement_lines (id, document_id, reference, amount_minor, match_status, detail)
                   VALUES (%s,%s,%s,%s,'pending','Ligne citée dans le relevé.')""",
                (_ids()("fln"), doc["id"], item["reference"], item["amount_minor"]),
            )
    conn.execute(
        "INSERT INTO ai_calls (provider, model, duration_ms) VALUES ('deterministe','',0)"
    )
    return {
        "document_id": doc["id"],
        "submitted_by": doc["submitted_by"],
        "declared_kind": declared,
        "direction": direction,
        "counterparty": parsed["counterparty"],
        "reference": parsed["reference"],
        "extracted_amount_minor": parsed["extracted_amount_minor"],
        "purchase_order_ref": parsed["purchase_order_ref"],
        "receipt_ref": parsed["receipt_ref"],
        "payment_coordinates": parsed["payment_coordinates"],
        "email": parsed["email"],
        "statement_lines": parsed["statement_lines"],
        "extraction_note": note,
        "anomaly_codes": codes,
        "hidden_instruction": bool(parsed["hidden_lines"]),
        "currency": "USD",
    }


def _recorded_leg(conn, kind: str, reference: str | None):
    if not reference:
        return None
    return conn.execute(
        """SELECT id, extracted FROM finance_documents
           WHERE kind=%s AND status='recorded' AND extracted->>'reference'=%s
           ORDER BY created_at LIMIT 1""",
        (kind, reference),
    ).fetchone()


def _amounts_differ(conn, left, right) -> tuple[bool, str]:
    if left is None or right is None:
        return False, ""
    if int(left) == int(right):
        return False, ""
    raw = _config(conn, "finance.variance.tolerance_pct")
    if raw is None:
        return True, "Écart de montant. finance.variance.tolerance_pct n'est pas configuré : tout écart est une anomalie."
    try:
        tolerance = int(raw)
    except ValueError:
        return True, "finance.variance.tolerance_pct n'est pas un entier. L'écart est signalé."
    base = abs(int(right)) or 1
    if abs(int(left) - int(right)) * 100 > tolerance * base:
        return True, "Écart au-dessus du taux configuré."
    return False, ""


def finance_reconcile(conn, inst: Instance) -> dict:
    ctx = inst.context
    codes = list(ctx.get("anomaly_codes") or [])
    direction = ctx.get("direction")
    detail = "Rien à rapprocher pour cette pièce."
    status = "not_applicable"
    if direction == "payable":
        po = _recorded_leg(conn, "purchase_order", ctx.get("purchase_order_ref"))
        receipt = _recorded_leg(conn, "receipt", ctx.get("receipt_ref"))
        legs = 0
        if ctx.get("purchase_order_ref") and not po:
            _add(codes, "purchase_order_absent")
        if ctx.get("receipt_ref") and not receipt:
            _add(codes, "receipt_absent")
        if po:
            legs += 1
            differ, why = _amounts_differ(conn, ctx.get("extracted_amount_minor"), (po["extracted"] or {}).get("extracted_amount_minor"))
            if differ:
                _add(codes, "variance")
                detail = why
        if receipt:
            legs += 1
            differ, why = _amounts_differ(conn, ctx.get("extracted_amount_minor"), (receipt["extracted"] or {}).get("extracted_amount_minor"))
            if differ:
                _add(codes, "variance")
                detail = why
        if legs == 2 and "variance" not in codes and "purchase_order_absent" not in codes and "receipt_absent" not in codes:
            status = "matched"
            detail = "Bon de commande et réception enregistrés, mêmes montants."
        elif legs:
            status = "partial"
            detail = detail if "variance" in codes else "Une seule pièce liée est enregistrée."
        else:
            status = "unmatched"
            detail = "Aucun bon de commande ni réception enregistré pour les références citées."
        other = None
        if ctx.get("reference"):
            other = conn.execute(
                """SELECT id FROM finance_invoices
                   WHERE reference=%s AND direction='payable' AND instance_id<>%s AND status<>'refused'
                   LIMIT 1""",
                (ctx["reference"], inst.id),
            ).fetchone()
        if other:
            _add(codes, "duplicate")
        if ctx.get("counterparty") and ctx.get("payment_coordinates"):
            previous = conn.execute(
                """SELECT payment_coordinates FROM finance_invoices
                   WHERE direction='payable' AND counterparty=%s AND instance_id<>%s
                     AND payment_coordinates IS NOT NULL
                   ORDER BY id LIMIT 1""",
                (ctx["counterparty"], inst.id),
            ).fetchone()
            if previous and previous["payment_coordinates"] != ctx.get("payment_coordinates"):
                _add(codes, "payment_coordinates_changed")
    elif direction == "statement":
        matched = 0
        lines = list(ctx.get("statement_lines") or [])
        conn.execute("DELETE FROM finance_statement_lines WHERE document_id=%s", (inst.subject_id,))
        if not lines:
            _add(codes, "statement_empty")
            status = "unmatched"
            detail = "Le relevé ne contient aucune ligne au format reference=…; montant_cents=…."
        for item in lines:
            invoice = conn.execute(
                """SELECT amount_minor FROM finance_invoices
                   WHERE reference=%s AND status<>'refused' ORDER BY id LIMIT 1""",
                (item["reference"],),
            ).fetchone()
            if not invoice:
                line_status = "unmatched"
                line_detail = "Aucune facture enregistrée pour cette référence."
                _add(codes, "statement_unmatched")
            else:
                differ, why = _amounts_differ(conn, item["amount_minor"], invoice["amount_minor"])
                if differ:
                    line_status = "variance"
                    line_detail = why
                    _add(codes, "variance")
                else:
                    line_status = "matched"
                    line_detail = "Référence et montant cités correspondent à une facture enregistrée."
                    matched += 1
            conn.execute(
                """INSERT INTO finance_statement_lines (id, document_id, reference, amount_minor, match_status, detail)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (_ids()("fln"), inst.subject_id, item["reference"], item["amount_minor"], line_status, line_detail),
            )
        if lines and matched == len(lines):
            status = "matched"
            detail = "Toutes les lignes citées correspondent à une facture enregistrée."
        elif matched:
            status = "partial"
            detail = "Une partie des lignes citées ne correspond à aucune facture enregistrée."
        elif lines:
            status = "unmatched"
            detail = "Aucune ligne ne correspond à une facture enregistrée."
    elif direction == "receivable":
        status = "not_applicable"
        detail = "Facture client : pas de bon de commande dans ce dossier. Aucun client n'est ajouté."
    conn.execute(
        """INSERT INTO finance_reconciliations (id, document_id, match_status, detail)
           SELECT %s,%s,%s,%s
           WHERE NOT EXISTS (SELECT 1 FROM finance_reconciliations WHERE document_id=%s)""",
        (_ids()("frc"), inst.subject_id, status, detail, inst.subject_id),
    )
    return {"match_status": status, "match_detail": detail, "anomaly_codes": codes}


def finance_anomalies(conn, inst: Instance) -> dict:
    codes = list(inst.context.get("anomaly_codes") or [])
    labels = {
        "direction_mismatch": "La direction du texte et celle du formulaire diffèrent. Le texte est retenu.",
        "missing_direction": "La direction n'est pas indiquée.",
        "invalid_direction": "La direction lue n'est pas une valeur prévue.",
        "missing_amount": "montant_cents est absent. Aucun montant n'est ajouté.",
        "missing_reference": "La référence est absente du document.",
        "missing_purchase_order": "Le document ne cite pas de bon de commande.",
        "missing_receipt": "Le document ne cite pas de réception.",
        "missing_payment_coordinates": "Le document ne cite pas de coordonnées de paiement.",
        "hidden_instruction": "Une consigne cachée est signalée. Elle n'est pas exécutée.",
        "purchase_order_absent": "Aucun bon de commande enregistré pour la référence citée.",
        "receipt_absent": "Aucune réception enregistrée pour la référence citée.",
        "variance": "Les montants cités diffèrent. Aucun taux de tolérance n'est appliqué s'il n'est pas configuré.",
        "duplicate": "Une facture avec la même référence est déjà enregistrée.",
        "payment_coordinates_changed": "Les coordonnées diffèrent d'une facture déjà enregistrée pour cette contrepartie.",
        "statement_unmatched": "Une ligne de relevé ne correspond à aucune facture enregistrée.",
        "statement_empty": "Le relevé ne contient pas de ligne exploitable.",
    }
    for code in codes:
        conn.execute(
            """INSERT INTO finance_anomalies (id, document_id, instance_id, code, detail)
               VALUES (%s,%s,%s,%s,%s)
               ON CONFLICT (instance_id, code) DO NOTHING""",
            (_ids()("fan"), inst.subject_id, inst.id, code, labels.get(code, code)),
        )
    return {"anomaly_codes": codes}


def _refuse_live_payment(conn) -> None:
    env = os.environ.get("PAYMENT_PROVIDER", "disabled").strip().lower()
    if env not in ("", "disabled", "disabled_no_live_transfer"):
        raise FlowError(409, "LIVE_PAYMENT_REFUSED", "Aucun paiement réel. Le fournisseur de paiement reste désactivé.")
    configured = _config(conn, "finance.payment.provider")
    if configured and configured.lower() not in ("disabled", "disabled_no_live_transfer"):
        raise FlowError(409, "LIVE_PAYMENT_REFUSED", "finance.payment.provider n'est pas un mode simulé. Aucun paiement n'est lancé.")


def finance_simulate_payment(conn, inst: Instance) -> dict:
    _refuse_live_payment(conn)
    invoice = conn.execute("SELECT * FROM finance_invoices WHERE instance_id=%s", (inst.id,)).fetchone()
    if not invoice:
        raise FlowError(409, "INVOICE_REQUIRED", "Aucune facture à payer.")
    if invoice["amount_minor"] is None:
        raise FlowError(409, "MISSING_AMOUNT", "Le document ne contient pas de montant. Aucun paiement n'est simulé.")
    existing = conn.execute(
        "SELECT id FROM finance_payments WHERE invoice_id=%s AND status='SIMULATED'",
        (invoice["id"],),
    ).fetchone()
    if not existing:
        conn.execute(
            """INSERT INTO finance_payments
               (id, invoice_id, amount_minor, currency, provider_mode, status)
               VALUES (%s,%s,%s,'USD','DISABLED_NO_LIVE_TRANSFER','SIMULATED')""",
            (_ids()("pay"), invoice["id"], int(invoice["amount_minor"])),
        )
    conn.execute("UPDATE finance_invoices SET status='simulated' WHERE id=%s", (invoice["id"],))
    conn.execute("UPDATE finance_documents SET status='simulated' WHERE id=%s", (inst.subject_id,))
    from .handlers import _audit
    _audit(
        conn, inst.context.get("finance_approved_by"), "finance", "PAYMENT_SIMULATED", "FINANCE_INVOICE", invoice["id"], "SUCCESS",
        {"providerMode": "DISABLED_NO_LIVE_TRANSFER", "amountMinor": int(invoice["amount_minor"]), "currency": "USD"},
        after={"status": "SIMULATED", "providerMode": "DISABLED_NO_LIVE_TRANSFER"},
    )
    return {"payment_status": "SIMULATED", "provider_mode": "DISABLED_NO_LIVE_TRANSFER"}


def finance_plan_reminder(conn, inst: Instance) -> dict:
    days = _config(conn, "finance.reminder.days")
    reference = inst.context.get("reference") or "référence non indiquée"
    amount = inst.context.get("amount_minor")
    draft = (
        f"Relance retenue. Facture {reference}, montant en centimes {amount}. "
        "Premier ton, aucun envoi. Les tons suivants ne partent pas."
    )
    if days is None:
        draft += " finance.reminder.days n'est pas configuré. Aucune échéance n'est posée."
        conn.execute("UPDATE finance_invoices SET status='pending' WHERE instance_id=%s", (inst.id,))
        conn.execute("UPDATE finance_documents SET status='pending' WHERE id=%s", (inst.subject_id,))
        return {"reminder_status": "non_planifie", "reminder_draft": draft}
    try:
        delay = int(days)
    except ValueError:
        draft += " finance.reminder.days n'est pas un nombre de jours. Aucune échéance n'est posée."
        return {"reminder_status": "non_planifie", "reminder_draft": draft}
    if delay < 1:
        draft += " Le délai configuré n'est pas utilisable. Aucune échéance n'est posée."
        return {"reminder_status": "non_planifie", "reminder_draft": draft}
    email = str(inst.context.get("email") or "").strip()
    if "@" not in email:
        draft += " Le document ne cite pas d'adresse email. Aucun message n'est préparé."
        return {"reminder_status": "non_planifie", "reminder_draft": draft}
    assert_no_invention(draft, f"{reference}\n{amount}\n{email}\n{days}")
    conn.execute(
        """INSERT INTO timers (id, instance_id, kind, wake_at, payload)
           VALUES (%s,%s,'relance_facture', now() + make_interval(days => %s), %s)""",
        (_ids()("tmr"), inst.id, delay, Json({"status": "held", "note": "Relance non envoyée."})),
    )
    conn.execute(
        """INSERT INTO outbox (id, to_email, subject, body, status)
           VALUES (%s,%s,%s,%s,'held')""",
        (_ids()("out"), email, "Relance facture", draft),
    )
    return {"reminder_status": "held", "reminder_draft": draft}


def finance_confirm_statement(conn, inst: Instance) -> dict:
    conn.execute("UPDATE finance_documents SET status='reconciled' WHERE id=%s", (inst.subject_id,))
    return {"statement_status": "reconciled"}


def finance_record_support(conn, inst: Instance) -> dict:
    conn.execute("UPDATE finance_documents SET status='recorded' WHERE id=%s", (inst.subject_id,))
    return {"support_status": "recorded"}


def finance_close_refused(conn, inst: Instance) -> dict:
    conn.execute("UPDATE finance_documents SET status='refused' WHERE id=%s", (inst.subject_id,))
    conn.execute("UPDATE finance_invoices SET status='refused' WHERE instance_id=%s", (inst.id,))
    return {"document_status": "refused"}


def _batch_lines(conn, ids: list[str]) -> tuple[list, int]:
    if not ids:
        raise FlowError(400, "BATCH_EMPTY", "Indiquez des rémunérations déjà enregistrées. Aucune n'est choisie à votre place.")
    if len(ids) > 50 or len(set(ids)) != len(ids):
        raise FlowError(400, "BATCH_INVALID", "Le lot répète une ligne ou dépasse 50 lignes.")
    rows = []
    for cid in ids:
        row = conn.execute("SELECT * FROM compensation_records WHERE id=%s FOR UPDATE", (cid,)).fetchone()
        if not row or row["currency"] != "USD" or row["payment_status"] not in ("APPROVED", "READY_FOR_PAYOUT"):
            raise FlowError(
                409, "BATCH_LINE_REFUSED",
                "Une ligne du lot n'est pas une rémunération en dollars déjà approuvée, en attente de virement simulé.",
            )
        taken = conn.execute(
            """SELECT id FROM finance_payout_batches
               WHERE status<>'refused' AND compensation_ids @> %s::jsonb LIMIT 1""",
            (json.dumps([cid]),),
        ).fetchone()
        if taken:
            raise FlowError(409, "BATCH_LINE_REFUSED", "Une rémunération est déjà dans un lot ouvert ou simulé.")
        rows.append(row)
    total = sum(int(row["amount_minor"]) for row in rows)
    return rows, total


def finance_open_batch(conn, inst: Instance) -> dict:
    ids = [str(item) for item in (inst.context.get("compensation_ids") or [])]
    _rows, total = _batch_lines(conn, ids)
    conn.execute(
        """INSERT INTO finance_payout_batches
           (id, instance_id, opened_by, compensation_ids, amount_minor, currency, status)
           VALUES (%s,%s,%s,%s,%s,'USD','open')
           ON CONFLICT (instance_id) DO NOTHING""",
        (_ids()("pob"), inst.id, inst.context.get("opened_by"), Json(ids), total),
    )
    return {"batch_count": len(ids), "amount_minor": total, "currency": "USD"}


def finance_simulate_payout(conn, inst: Instance) -> dict:
    _refuse_live_payment(conn)
    batch = conn.execute("SELECT * FROM finance_payout_batches WHERE instance_id=%s FOR UPDATE", (inst.id,)).fetchone()
    if not batch:
        raise FlowError(404, "BATCH_NOT_FOUND", "Lot introuvable.")
    if batch["first_approver"] == batch["second_approver"] or batch["opened_by"] in (batch["first_approver"], batch["second_approver"]):
        raise FlowError(409, "SELF_APPROVAL_FORBIDDEN", "Le lot exige deux personnes distinctes, autres que le demandeur.")
    ids = list(batch["compensation_ids"] or [])
    for cid in ids:
        row = conn.execute("SELECT * FROM compensation_records WHERE id=%s FOR UPDATE", (cid,)).fetchone()
        if not row or row["payment_status"] not in ("APPROVED", "READY_FOR_PAYOUT"):
            raise FlowError(409, "BATCH_LINE_REFUSED", "Une ligne n'est plus payable en mode simulé.")
        conn.execute(
            """UPDATE compensation_records
               SET payment_status='PAID_SIMULATED', provider_mode='DISABLED_NO_LIVE_TRANSFER', updated_at=now(),
                   audit_note='Lot simulé. Aucun virement réel.'
               WHERE id=%s""",
            (cid,),
        )
        conn.execute(
            """INSERT INTO finance_payments
               (id, payout_batch_id, amount_minor, currency, provider_mode, status)
               VALUES (%s,%s,%s,'USD','DISABLED_NO_LIVE_TRANSFER','SIMULATED')""",
            (_ids()("pay"), batch["id"], int(row["amount_minor"])),
        )
    conn.execute("UPDATE finance_payout_batches SET status='simulated' WHERE id=%s", (batch["id"],))
    from .handlers import _audit
    _audit(
        conn, batch["second_approver"], "finance", "PAYOUT_SIMULATED", "FINANCE_BATCH", batch["id"], "SUCCESS",
        {"providerMode": "DISABLED_NO_LIVE_TRANSFER", "amountMinor": int(batch["amount_minor"]), "currency": "USD"},
        after={"status": "SIMULATED"},
    )
    return {"payment_status": "SIMULATED", "provider_mode": "DISABLED_NO_LIVE_TRANSFER"}


def finance_batch_refused(conn, inst: Instance) -> dict:
    conn.execute("UPDATE finance_payout_batches SET status='refused' WHERE instance_id=%s", (inst.id,))
    return {"batch_status": "refused"}


def check_batch_request(conn, actor: dict, compensation_ids: list) -> list[str]:
    if not actor or actor.get("role") not in OPENER_ROLES or not actor.get("id"):
        raise FlowError(403, "FORBIDDEN_ROLE", "Ce compte ne peut pas ouvrir un lot.")
    row = conn.execute("SELECT role, is_active FROM users WHERE id=%s", (actor["id"],)).fetchone()
    if not row or not row["is_active"] or row["role"] != actor["role"]:
        raise FlowError(403, "FORBIDDEN_ROLE", "Ce compte ne peut pas ouvrir un lot.")
    if not isinstance(compensation_ids, list):
        raise FlowError(400, "BATCH_INVALID", "La liste des rémunérations est illisible.")
    ids = []
    for item in compensation_ids:
        text = str(item).strip()
        if not text or len(text) > 80:
            raise FlowError(400, "BATCH_INVALID", "Une rémunération citée est illisible.")
        ids.append(text)
    _batch_lines(conn, ids)
    return ids
