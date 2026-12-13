"""Stored definitions, due timers, and an administrator retry. No mail is sent."""
import os

import pytest

from solob_flow.definition import sync
from solob_flow.engine import RULES
from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.service import connect, fire_timers, kick_pending, retry_dead_step, start_inquiry

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def test_yaml_and_rules_are_stored_and_a_run_keeps_its_version(db_url):
    with connect(db_url) as conn:
        sync(conn)
        sync(conn)
        rows = conn.execute(
            "SELECT definition_key, version FROM workflow_definitions ORDER BY definition_key"
        ).fetchall()
        assert [(r["definition_key"], r["version"]) for r in rows] == [
            ("business_sales_quote", 1),
            ("finance_document", 1),
            ("finance_payout_batch", 1),
            ("purchase_request", 1),
            ("staffing_language_mission", 3),
            ("support_ticket", 1),
        ]
        body = conn.execute(
            "SELECT body FROM workflow_definitions WHERE definition_key='staffing_language_mission' AND version=3"
        ).fetchone()["body"]
        assert "type: regle" in body and "finance_amount_ready" in body
        rules = conn.execute("SELECT rule_key, body FROM rules_versions ORDER BY rule_key").fetchall()
        assert len(rules) == len(RULES)
        finance = next(r for r in rules if r["rule_key"] == "finance_amount_ready")
        assert "Aucun seuil" in finance["body"] and "USD" in finance["body"]
        iid = "inq_" + os.urandom(4).hex()
        conn.execute(
            """INSERT INTO public_inquiries
               (id, kind, service, full_name, email, organization, availability, skills, languages, message)
               VALUES (%s,'talent','staffing','Kofi Version','kofi.version@example.org','Cotonou','plein','Relecture','fon','Candidature de version.')""",
            (iid,),
        )
        started = start_inquiry(conn, iid, "w" * 40)
        stored = conn.execute(
            "SELECT definition_key, definition_version FROM workflow_runs WHERE id=%s",
            (started["instanceId"],),
        ).fetchone()
        assert stored["definition_key"] == "staffing_language_mission" and stored["definition_version"] == 3


def test_a_due_timer_is_marked_and_nothing_is_sent(db_url):
    with connect(db_url) as conn:
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES ('flw_timer','business_sales_quote',1,'public_inquiry','inq_timer','waiting_human','await_outcome','{}','timer:1')"""
        )
        conn.execute(
            """INSERT INTO timers (id, instance_id, kind, wake_at, payload)
               VALUES ('tmr_due','flw_timer','relance_j3', now() - interval '1 minute', '{"status":"held"}'::jsonb)"""
        )
        conn.execute(
            """INSERT INTO outbox (id, to_email, subject, body, status)
               VALUES ('out_held','personne@example.org','Relance','Relance non envoyée.','held')"""
        )
        assert fire_timers(conn) == 1
        assert fire_timers(conn) == 0
        assert conn.execute("SELECT fired_at IS NOT NULL AS fired FROM timers WHERE id='tmr_due'").fetchone()["fired"] is True
        assert conn.execute("SELECT status FROM outbox WHERE id='out_held'").fetchone()["status"] == "held"
        event = conn.execute(
            "SELECT payload FROM step_runs WHERE instance_id='flw_timer' AND event_type='timer_fired'"
        ).fetchone()
        assert event["payload"]["held"] is True
        assert kick_pending(conn) >= 0


def test_only_an_administrator_can_retry_a_dead_step(db_url):
    with connect(db_url) as conn:
        iid = "inq_" + os.urandom(4).hex()
        conn.execute(
            """INSERT INTO public_inquiries
               (id, kind, service, full_name, email, organization, availability, skills, languages, message)
               VALUES (%s,'talent','staffing','Ama Reprise','ama.retry@example.org','Cotonou','plein','Relecture','fon','Candidature à reprendre.')""",
            (iid,),
        )
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES ('flw_dead','staffing_language_mission',2,'public_inquiry',%s,'failed','intake','{}','inquiry:dead')""",
            (iid,),
        )
        job = conn.execute(
            """INSERT INTO step_jobs (instance_id, step, idempotency_key, status, attempts, max_attempts, last_error)
               VALUES ('flw_dead','intake','flw_dead:intake','dead',5,5,'FLOW_STEP_FAILED')
               RETURNING id"""
        ).fetchone()["id"]
        finance = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'finance.retry@example.org','x','Compta','finance','core')""",
            (finance,),
        )
        with pytest.raises(FlowError) as denied:
            retry_dead_step(conn, job, {"id": finance, "role": "finance"})
        assert denied.value.code == "ADMIN_REQUIRED"
        assert conn.execute("SELECT status FROM step_jobs WHERE id=%s", (job,)).fetchone()["status"] == "dead"
        boss = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'admin.retry@example.org','x','Admin','admin','core')""",
            (boss,),
        )
        resumed = retry_dead_step(conn, job, {"id": boss, "role": "admin"})
        assert resumed["step"] == "offer_review"
        assert conn.execute("SELECT status FROM step_jobs WHERE id=%s", (job,)).fetchone()["status"] == "done"
        assert conn.execute(
            "SELECT before_state, after_state FROM audit_events WHERE action='STEP_RETRIED' AND target_id=%s",
            (str(job),),
        ).fetchone()["before_state"]["status"] == "dead"
