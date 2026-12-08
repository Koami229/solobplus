"""Sales: qualify from the form, draft without a price, finance approval, then an explicit send."""
import os

import pytest

from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.sales import assert_no_invention
from solob_flow.service import connect, decide_human, edit_proposal, set_amount, start_quote

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def _user(conn, email, role, pillar):
    uid = new_id("usr")
    conn.execute(
        "INSERT INTO users (id, email, password_hash, full_name, role, pillar) VALUES (%s,%s,'x','Vente',%s,%s)",
        (uid, email, role, pillar),
    )
    return {"id": uid, "role": role, "email": email}


def test_draft_refuses_a_currency_that_is_not_in_the_dossier():
    with pytest.raises(FlowError) as caught:
        assert_no_invention("Tarif 10 USD", "Annotation audio")
    assert caught.value.code == "INVENTED_TERM"
    assert_no_invention("Le message dit USD", "Le message dit USD")


def test_quote_waits_for_a_human_then_finance_then_an_explicit_send(db_url):
    with connect(db_url) as conn:
        iid = "inq_" + os.urandom(4).hex()
        conn.execute(
            """INSERT INTO public_inquiries
               (id, kind, service, full_name, email, organization, availability, skills, languages, message)
               VALUES (%s,'quote','studio','Awa Diallo','awa.sales@example.org','','', '', 'fon',
                       'Annotation audio en fon. Échéance 2026-12-20.')""",
            (iid,),
        )
        started = start_quote(conn, iid)
        assert started["step"] == "proposal_review"
        inst = started["instanceId"]
        ctx = conn.execute("SELECT context FROM flow_instances WHERE id=%s", (inst,)).fetchone()["context"]
        assert ctx["category"] is None
        assert ctx["urgency"] == "2026-12-20"
        assert ctx["completeness"] == 100
        assert "Aucune source publique" in ctx["research_note"]
        assert "USD" not in ctx["draft_text"] and "FCFA" not in ctx["draft_text"]
        assert conn.execute("SELECT COUNT(*) AS n FROM flow_outbox WHERE to_email='awa.sales@example.org'").fetchone()["n"] == 0
        seller = _user(conn, "seller.sales@example.org", "reviewer", "business")
        with pytest.raises(FlowError):
            edit_proposal(conn, inst, seller, "Le prix est 10 USD.", "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION")
        edit_proposal(conn, inst, seller, ctx["draft_text"], "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION")
        held = decide_human(conn, inst, "approve", "", seller)
        assert held["step"] == "finance_amount"
        boss = _user(conn, "boss.sales@example.org", "admin", "core")
        with pytest.raises(FlowError) as denied:
            decide_human(conn, inst, "approve", "", boss)
        assert denied.value.code == "FINANCE_ROLE_REQUIRED"
        set_amount(conn, inst, 2500, boss)
        payer = _user(conn, "payer.sales@example.org", "finance", "core")
        ready = decide_human(conn, inst, "approve", "", payer)
        assert ready["step"] == "await_send"
        assert conn.execute("SELECT COUNT(*) AS n FROM flow_outbox WHERE to_email='awa.sales@example.org' AND status='logged'").fetchone()["n"] == 0
        sent = decide_human(conn, inst, "send", "", seller)
        assert sent["step"] == "await_outcome"
        assert conn.execute("SELECT COUNT(*) AS n FROM flow_outbox WHERE to_email='awa.sales@example.org' AND status='logged'").fetchone()["n"] == 1
        assert conn.execute("SELECT COUNT(*) AS n FROM flow_outbox WHERE to_email='awa.sales@example.org' AND status='held'").fetchone()["n"] == 2
        won = decide_human(conn, inst, "won", "Le besoin décrit correspond au service demandé.", seller)
        assert won["step"] == "won"
        project = conn.execute(
            "SELECT service_category, currency, budget_amount_cents FROM business_projects WHERE id=%s",
            (conn.execute("SELECT project_id FROM flow_proposals WHERE instance_id=%s", (inst,)).fetchone()["project_id"],),
        ).fetchone()
        assert project["service_category"] == "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION"
        assert project["currency"] == "USD" and project["budget_amount_cents"] == 2500
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='approval.amount.sales_proposal_usd'").fetchone()["value_text"] is None
