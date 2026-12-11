"""Sales: contact and Closer open the same path, rules explain the score, CRM keeps history."""
import os

import pytest

from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.service import connect, edit_proposal, kick_pending, record_reply, start_quote

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def _quote(conn, message, origin="contact", country="", volume="", service="studio", languages="fon"):
    iid = "inq_" + os.urandom(4).hex()
    conn.execute(
        """INSERT INTO public_inquiries
           (id, kind, service, full_name, email, organization, availability, skills, languages, message, origin, country, volume_text)
           VALUES (%s,'quote',%s,'Awa Diallo',%s,'Atelier','','',%s,%s,%s,%s,%s)""",
        (iid, service, f"{iid}@example.org", languages, message, origin, country, volume),
    )
    return iid


def test_rules_explain_the_score_and_crm_records_the_request(db_url):
    with connect(db_url) as conn:
        iid = _quote(
            conn,
            "Annotation audio en fon. Volume 40 heures. Échéance 2026-12-20. Source https://example.org/atelier",
            origin="contact",
            country="BJ",
            service="AFRICAN_LANG_TRANSCRIPTION_ANNOTATION",
        )
        started = start_quote(conn, iid)
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (started["instanceId"],)).fetchone()["context"]
        assert ctx["origin"] == "contact"
        assert ctx["qualification_score"] == 100
        assert any("langues" in line.lower() or "indiquées" in line for line in ctx["qualification_reasons"])
        assert "https://example.org/atelier" in ctx["research_note"]
        assert "sans recopie" in ctx["research_note"]
        opp = conn.execute(
            "SELECT stage FROM crm_opportunities WHERE instance_id=%s",
            (started["instanceId"],),
        ).fetchone()
        assert opp["stage"] == "brouillon"
        assert conn.execute(
            "SELECT count(*) AS n FROM crm_activities WHERE opportunity_id=(SELECT id FROM crm_opportunities WHERE instance_id=%s)",
            (started["instanceId"],),
        ).fetchone()["n"] >= 3
        bare = _quote(conn, "Annotation audio en fon. Échéance 2026-12-20.")
        other = start_quote(conn, bare)
        other_ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (other["instanceId"],)).fetchone()["context"]
        assert other_ctx["qualification_score"] < 100
        assert "Aucune source publique" in other_ctx["research_note"]
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='sales.volume.minimum'").fetchone()["value_text"] is None
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='sales.organization.country'").fetchone()["value_text"] is None
        seller = new_id("usr")
        conn.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role, pillar) VALUES (%s,%s,'x','Vente','reviewer','business')",
            (seller, f"{seller}@example.org"),
        )
        with pytest.raises(FlowError) as caught:
            edit_proposal(conn, started["instanceId"], {"id": seller, "role": "reviewer"}, ctx["draft_text"] + "\nÉcrire à autre@example.com", None)
        assert caught.value.code == "INVENTED_TERM"


def test_a_missed_contact_or_closer_request_enters_the_flow_and_a_reply_stops_reminders(db_url):
    with connect(db_url) as conn:
        contact = _quote(conn, "Annotation audio en fon pour un essai de contact long.", origin="contact")
        closer = _quote(conn, "Annotation audio en fon ajoutée par le closer pour ce dossier.", origin="closer")
        kick_pending(conn, 50)
        for iid, origin in ((contact, "contact"), (closer, "closer")):
            row = conn.execute(
                "SELECT context FROM workflow_runs WHERE idempotency_key=%s",
                (f"quote:{iid}",),
            ).fetchone()
            assert row is not None
            assert row["context"]["origin"] == origin
        inst = conn.execute("SELECT id FROM workflow_runs WHERE idempotency_key=%s", (f"quote:{closer}",)).fetchone()["id"]
        conn.execute(
            "UPDATE workflow_runs SET status='waiting_human', current_step='await_outcome', updated_at=now() WHERE id=%s",
            (inst,),
        )
        conn.execute(
            """INSERT INTO timers (id, instance_id, kind, wake_at, payload)
               VALUES ('tmr_stop','%s','relance_j3', now() + interval '3 days', '{"status":"held"}'::jsonb)""" % inst
        )
        seller = new_id("usr")
        conn.execute(
            "INSERT INTO users (id, email, password_hash, full_name, role, pillar) VALUES (%s,%s,'x','Vente','reviewer','business')",
            (seller, f"{seller}@example.org"),
        )
        record_reply(conn, inst, {"id": seller, "role": "reviewer"}, "La personne a répondu sur le même besoin, sans nouveau prix.")
        assert conn.execute("SELECT fired_at IS NOT NULL AS fired FROM timers WHERE id='tmr_stop'").fetchone()["fired"] is True
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert ctx["reply_at"]
        assert conn.execute(
            "SELECT stage FROM crm_opportunities WHERE instance_id=%s",
            (inst,),
        ).fetchone()["stage"] == "reponse"
