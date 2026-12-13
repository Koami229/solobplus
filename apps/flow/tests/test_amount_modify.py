"""Finance may change an amount already entered. The history is kept."""
import os

import psycopg
import pytest

from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.service import (
    apply_command,
    connect,
    decide_human,
    edit_proposal,
    modify_amount,
    set_amount,
    start_inquiry,
    start_quote,
    submit_test,
)

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def passing(code: str) -> dict:
    return {
        "q1": f"Je confirme la langue {code} pour le controle de cette candidature SOLOB aujourd'hui.",
        "q2": "Le moteur school corrige ce controle automatique de la candidature de staffing.",
    }


def user(conn, email, role, pillar="core", active=True):
    uid = new_id("usr")
    conn.execute(
        """INSERT INTO users (id, email, password_hash, full_name, role, pillar, is_active)
           VALUES (%s,%s,'x','Montant',%s,%s,%s)""",
        (uid, email, role, pillar, active),
    )
    return {"id": uid, "role": role, "email": email}


def expect(code, fn):
    with pytest.raises(FlowError) as caught:
        fn()
    assert caught.value.code == code
    return caught.value


def revisions(conn, instance_id):
    return conn.execute(
        """SELECT previous_amount_minor, new_amount_minor, reason, actor_id, actor_role,
                  approval_revoked, created_at
           FROM flow_amount_revisions WHERE instance_id=%s ORDER BY created_at, id""",
        (instance_id,),
    ).fetchall()


def test_staffing_finance_modifies_before_and_after_assignment(db_url):
    with connect(db_url) as conn:
        iid = "inq_" + os.urandom(4).hex()
        conn.execute(
            """INSERT INTO public_inquiries
               (id, kind, service, full_name, email, organization, availability, skills, languages, message)
               VALUES (%s,'talent','staffing','Ama Modif','ama.modify@example.org','Cotonou','plein','Relecture','Français, fon','Candidature pour modifier un montant.')""",
            (iid,),
        )
        token = "m" * 40
        started = start_inquiry(conn, iid, token)
        inst = started["instanceId"]
        payer = user(conn, "finance.modify@example.org", "finance")
        boss = user(conn, "admin.modify@example.org", "admin")
        reviewer = user(conn, "revue.modify@example.org", "reviewer", "business")
        expect("AMOUNT_WINDOW_CLOSED", lambda: modify_amount(conn, inst, 1000, "Trop tôt.", payer))
        code = conn.execute("SELECT context->>'language_code' AS c FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["c"]
        assert started["step"] == "offer_review"
        decide_human(conn, inst, "approve", "", reviewer)
        scored = submit_test(conn, inst, token, passing(code))
        assert scored["step"] == "test_review"
        decide_human(conn, inst, "approve", "", reviewer)
        decide_human(conn, inst, "approve", "Créneau proposé par le recruteur.", reviewer)
        held = decide_human(conn, inst, "approve", "", reviewer)
        assert held["step"] == "finance_amount"
        expect(
            "AMOUNT_NOT_ENTERED",
            lambda: modify_amount(conn, inst, 1600, "Rien n'est saisi.", payer),
        )
        set_amount(conn, inst, 1500, boss)
        expect("REASON_REQUIRED", lambda: modify_amount(conn, inst, 1600, "   ", payer))
        expect("AMOUNT_MODIFY_FORBIDDEN", lambda: modify_amount(conn, inst, 1600, "L'admin ne modifie pas.", boss))
        expect("AMOUNT_MODIFY_FORBIDDEN", lambda: modify_amount(conn, inst, 1600, "Le relecteur ne modifie pas.", reviewer))
        inactive = user(conn, "finance.off.modify@example.org", "finance", active=False)
        expect("AMOUNT_MODIFY_FORBIDDEN", lambda: modify_amount(conn, inst, 1600, "Compte inactif.", inactive))
        expect("AMOUNT_UNCHANGED", lambda: modify_amount(conn, inst, 1500, "Même montant.", payer))
        expect("INVALID_AMOUNT", lambda: modify_amount(conn, inst, -1, "Montant négatif.", payer))

        before = modify_amount(conn, inst, 1600, "Ajustement avant approbation.", payer)
        assert before["step"] == "finance_amount"
        assert before["amountCents"] == 1600
        task = conn.execute(
            "SELECT status FROM human_tasks WHERE instance_id=%s AND step='finance_amount'",
            (inst,),
        ).fetchone()
        assert task is None or task["status"] == "pending"
        first = revisions(conn, inst)
        assert len(first) == 1
        assert first[0]["previous_amount_minor"] == 1500
        assert first[0]["new_amount_minor"] == 1600
        assert first[0]["approval_revoked"] is False
        assert first[0]["actor_id"] == payer["id"]
        assert first[0]["actor_role"] == "finance"
        assert first[0]["reason"] == "Ajustement avant approbation."
        assert first[0]["created_at"] is not None
        expect("AMOUNT_LOCKED", lambda: set_amount(conn, inst, 1111, boss))

        waiting = decide_human(conn, inst, "approve", "", payer)
        assert waiting["step"] == "onboarding"
        decided = decide_human(conn, inst, "approve", "", reviewer, {
            "checklist_contract": True, "checklist_consent": True, "checklist_payment": True,
        })
        assert decided["status"] == "completed"
        assert conn.execute("SELECT amount_minor FROM business_tasks WHERE id=%s", (decided["taskId"],)).fetchone()["amount_minor"] == 1600

        changed = modify_amount(conn, inst, 1800, "Le besoin réel est plus long.", payer)
        assert changed["step"] == "finance_amount"
        assert changed["amountCents"] == 1800
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert "finance_approved_by" not in ctx
        assert ctx["amount_minor"] == 1800
        task_row = conn.execute("SELECT amount_minor FROM business_tasks WHERE id=%s", (decided["taskId"],)).fetchone()
        comp = conn.execute(
            "SELECT amount_minor, payment_status, approved_by_user_id FROM compensation_records WHERE task_id=%s",
            (decided["taskId"],),
        ).fetchone()
        project = conn.execute(
            "SELECT amount_minor, estimated_amount_minor FROM business_projects WHERE id=%s",
            (ctx["project_id"],),
        ).fetchone()
        assert task_row["amount_minor"] == 1800
        assert comp["amount_minor"] == 1800 and comp["payment_status"] == "PENDING" and comp["approved_by_user_id"] is None
        assert project["amount_minor"] == 1800 and project["estimated_amount_minor"] == 1800
        approval = conn.execute(
            "SELECT status, decided_by FROM human_tasks WHERE instance_id=%s AND step='finance_amount'",
            (inst,),
        ).fetchone()
        assert approval["status"] == "pending" and approval["decided_by"] is None
        amount_row = conn.execute(
            "SELECT amount_minor, status, finance_approved_by FROM flow_amounts WHERE instance_id=%s AND purpose='staffing_mission'",
            (inst,),
        ).fetchone()
        assert amount_row["amount_minor"] == 1800 and amount_row["status"] == "pending" and amount_row["finance_approved_by"] is None

        history = revisions(conn, inst)
        assert len(history) == 2
        assert history[0]["previous_amount_minor"] == 1500 and history[0]["new_amount_minor"] == 1600
        assert history[0]["approval_revoked"] is False
        assert history[1]["previous_amount_minor"] == 1600 and history[1]["new_amount_minor"] == 1800
        assert history[1]["approval_revoked"] is True
        assert history[1]["reason"] == "Le besoin réel est plus long."
        events = conn.execute(
            """SELECT step, payload FROM step_runs
               WHERE instance_id=%s AND event_type='amount_modified' ORDER BY id""",
            (inst,),
        ).fetchall()
        assert len(events) == 2
        assert events[0]["payload"]["previousAmountMinor"] == 1500
        assert events[0]["payload"]["newAmountMinor"] == 1600
        assert events[1]["step"] == "done"
        assert events[1]["payload"]["approvalRevoked"] is True
        audits = conn.execute(
            """SELECT redacted_metadata_json FROM audit_events
               WHERE target_id=%s AND action='AMOUNT_MODIFIED' ORDER BY created_at""",
            (inst,),
        ).fetchall()
        assert len(audits) == 2
        assert audits[0]["redacted_metadata_json"]["newAmountMinor"] == 1600
        assert audits[1]["redacted_metadata_json"]["previousAmountMinor"] == 1600
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE flow_amount_revisions SET reason='écrasé' WHERE instance_id=%s", (inst,))
        assert revisions(conn, inst)[1]["reason"] == "Le besoin réel est plus long."

        again_wait = decide_human(conn, inst, "approve", "", payer)
        assert again_wait["step"] == "onboarding"
        again = decide_human(conn, inst, "approve", "", reviewer, {
            "checklist_contract": True, "checklist_consent": True, "checklist_payment": True,
        })
        assert again["status"] == "completed"
        assert again["taskId"] == decided["taskId"]
        comp = conn.execute(
            "SELECT amount_minor, approved_by_user_id, payment_status FROM compensation_records WHERE task_id=%s",
            (decided["taskId"],),
        ).fetchone()
        assert comp["amount_minor"] == 1800 and comp["approved_by_user_id"] == payer["id"] and comp["payment_status"] == "PENDING"
        assert conn.execute("SELECT COUNT(*) AS n FROM business_tasks WHERE id=%s", (decided["taskId"],)).fetchone()["n"] == 1
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert ctx["finance_approved_by"] == payer["id"] and ctx["amount_minor"] == 1800

        conn.execute("UPDATE compensation_records SET payment_status='APPROVED' WHERE task_id=%s", (decided["taskId"],))
        expect("AMOUNT_WINDOW_CLOSED", lambda: modify_amount(conn, inst, 1900, "Trop tard.", payer))
        assert conn.execute("SELECT amount_minor FROM business_tasks WHERE id=%s", (decided["taskId"],)).fetchone()["amount_minor"] == 1800
        assert len(revisions(conn, inst)) == 2


def test_sales_finance_modifies_until_the_send_is_recorded(db_url):
    with connect(db_url) as conn:
        iid = "inq_" + os.urandom(4).hex()
        conn.execute(
            """INSERT INTO public_inquiries
               (id, kind, service, full_name, email, organization, availability, skills, languages, message)
               VALUES (%s,'quote','studio','Awa Modif','awa.modify@example.org','','','','fon',
                       'Annotation audio en fon. Échéance 2026-12-20.')""",
            (iid,),
        )
        started = start_quote(conn, iid)
        inst = started["instanceId"]
        seller = user(conn, "seller.modify@example.org", "reviewer", "business")
        boss = user(conn, "boss.modify.sales@example.org", "admin")
        payer = user(conn, "payer.modify.sales@example.org", "finance")
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        edit_proposal(conn, inst, seller, ctx["draft_text"], "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION")
        held = decide_human(conn, inst, "approve", "", seller)
        assert held["step"] == "finance_amount"
        set_amount(conn, inst, 2500, boss)
        early = modify_amount(conn, inst, 2600, "Ajustement avant approbation.", payer)
        assert early["step"] == "finance_amount" and early["amountCents"] == 2600
        assert revisions(conn, inst)[0]["approval_revoked"] is False
        ready = decide_human(conn, inst, "approve", "", payer)
        assert ready["step"] == "await_send"
        assert conn.execute("SELECT COUNT(*) AS n FROM outbox WHERE to_email='awa.modify@example.org'").fetchone()["n"] == 0

        status, body = apply_command(
            conn, command="modify_amount", instance_id=inst, access_token=None, actor=payer,
            reason="Ajustement avant envoi.", answers=None, idempotency_key="sales-mod-1", amount_cents=2700,
        )
        assert status == 200 and body["step"] == "finance_amount" and body["amountCents"] == 2700
        status2, body2 = apply_command(
            conn, command="modify_amount", instance_id=inst, access_token=None, actor=payer,
            reason="Un autre motif qui ne doit pas s'appliquer.", answers=None, idempotency_key="sales-mod-1", amount_cents=9999,
        )
        assert status2 == 200 and body2 == body
        assert conn.execute("SELECT context->>'amount_minor' AS a FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["a"] == "2700"
        history = revisions(conn, inst)
        assert len(history) == 2
        assert history[1]["previous_amount_minor"] == 2600 and history[1]["new_amount_minor"] == 2700
        assert history[1]["approval_revoked"] is True
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert "finance_approved_by" not in ctx
        expect("AMOUNT_MODIFY_FORBIDDEN", lambda: modify_amount(conn, inst, 2800, "Interdit.", boss))

        resent = decide_human(conn, inst, "approve", "", payer)
        assert resent["step"] == "await_send"
        sent = decide_human(conn, inst, "send", "", seller)
        assert sent["step"] == "await_outcome"
        expect("AMOUNT_WINDOW_CLOSED", lambda: modify_amount(conn, inst, 3000, "Après l'envoi.", payer))
        assert len(revisions(conn, inst)) == 2
        won = decide_human(conn, inst, "won", "Le besoin décrit correspond au service demandé.", seller)
        assert won["step"] == "won"
        project = conn.execute(
            """SELECT p.amount_minor, p.currency FROM business_projects p
               JOIN flow_proposals f ON f.project_id=p.id WHERE f.instance_id=%s""",
            (inst,),
        ).fetchone()
        assert project["currency"] == "USD" and project["amount_minor"] == 2700
