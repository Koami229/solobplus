"""Audit rows and step history can only grow. An initial amount correction is kept."""
import os

import psycopg
import pytest

from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.service import connect, modify_amount, set_amount

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def _refused(conn, sql, args):
    with pytest.raises(psycopg.Error):
        conn.execute(sql, args)


def test_execution_roles_cannot_change_audit_or_step_history(db_url):
    with connect(db_url) as conn:
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES ('flw_audit_only','staffing_language_mission',2,'public_inquiry','inq_audit_only','running','intake','{}','audit:only')"""
        )
        conn.execute(
            """INSERT INTO audit_events
               (id, actor_role, pillar, action, target_type, target_id, status, before_state, after_state)
               VALUES ('aud_only','finance','business','AMOUNT_ENTERED','FLOW_INSTANCE','flw_audit_only','SUCCESS',NULL,'{"amountMinor":100}'::jsonb)"""
        )
        conn.execute(
            """INSERT INTO step_runs (instance_id, step, event_type, actor_role, payload, before_state, after_state)
               VALUES ('flw_audit_only','finance_amount','amount_entered','finance','{}'::jsonb,NULL,'{"amountMinor":100}'::jsonb)"""
        )
        step_id = conn.execute("SELECT id FROM step_runs WHERE instance_id='flw_audit_only'").fetchone()["id"]
        for role in ("solob_worker", "solob_app"):
            conn.execute(f"SET ROLE {role}")
            _refused(conn, "UPDATE audit_events SET action='CHANGED' WHERE id=%s", ("aud_only",))
            _refused(conn, "DELETE FROM audit_events WHERE id=%s", ("aud_only",))
            _refused(conn, "UPDATE step_runs SET event_type='changed' WHERE id=%s", (step_id,))
            _refused(conn, "DELETE FROM step_runs WHERE id=%s", (step_id,))
        conn.execute("RESET ROLE")
        assert conn.execute("SELECT action FROM audit_events WHERE id='aud_only'").fetchone()["action"] == "AMOUNT_ENTERED"
        assert conn.execute("SELECT event_type FROM step_runs WHERE id=%s", (step_id,)).fetchone()["event_type"] == "amount_entered"
    with psycopg.connect(db_url, autocommit=True) as owner:
        with pytest.raises(psycopg.Error) as caught:
            owner.execute("UPDATE audit_events SET action='CHANGED' WHERE id='aud_only'")
        assert "Ajout seul" in str(caught.value)
        with pytest.raises(psycopg.Error) as caught:
            owner.execute("DELETE FROM step_runs WHERE instance_id='flw_audit_only'")
        assert "Ajout seul" in str(caught.value)
        assert owner.execute("SELECT count(*) FROM audit_events WHERE id='aud_only'").fetchone()[0] == 1


def test_initial_amount_correction_keeps_the_previous_value(db_url):
    with connect(db_url) as conn:
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES ('flw_amount_set','staffing_language_mission',2,'public_inquiry','inq_amount_set','waiting_human','finance_amount','{}','amount:set')"""
        )
        boss = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'admin.audit.amount@example.org','x','Admin','admin','core')""",
            (boss,),
        )
        actor = {"id": boss, "role": "admin"}
        set_amount(conn, "flw_amount_set", 1500, actor)
        assert conn.execute("SELECT count(*) AS n FROM flow_amount_revisions WHERE instance_id='flw_amount_set'").fetchone()["n"] == 0
        set_amount(conn, "flw_amount_set", 1600, actor)
        set_amount(conn, "flw_amount_set", 1700, actor)
        rows = conn.execute(
            """SELECT previous_amount_minor, new_amount_minor, actor_id, change_kind
               FROM flow_amount_revisions WHERE instance_id='flw_amount_set' ORDER BY created_at, id""",
        ).fetchall()
        assert [(r["previous_amount_minor"], r["new_amount_minor"], r["actor_id"], r["change_kind"]) for r in rows] == [
            (1500, 1600, boss, "set"),
            (1600, 1700, boss, "set"),
        ]
        audits = conn.execute(
            """SELECT before_state, after_state FROM audit_events
               WHERE target_id='flw_amount_set' AND action='AMOUNT_CORRECTED' ORDER BY created_at, id""",
        ).fetchall()
        assert audits[0]["before_state"]["amountMinor"] == 1500
        assert audits[0]["after_state"]["amountMinor"] == 1600
        assert audits[1]["before_state"]["amountMinor"] == 1600
        events = conn.execute(
            """SELECT before_state, after_state FROM step_runs
               WHERE instance_id='flw_amount_set' AND event_type='amount_corrected' ORDER BY id""",
        ).fetchall()
        assert events[0]["before_state"]["amountMinor"] == 1500 and events[1]["after_state"]["amountMinor"] == 1700
        payer = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'finance.audit.amount@example.org','x','Compta','finance','core')""",
            (payer,),
        )
        modify_amount(conn, "flw_amount_set", 1800, "Ajustement comptable.", {"id": payer, "role": "finance"})
        with pytest.raises(FlowError) as caught:
            set_amount(conn, "flw_amount_set", 1900, actor)
        assert caught.value.code == "AMOUNT_LOCKED"
        assert conn.execute(
            "SELECT previous_amount_minor, new_amount_minor FROM flow_amount_revisions WHERE instance_id='flw_amount_set' AND change_kind='set' ORDER BY created_at, id"
        ).fetchall()[0]["previous_amount_minor"] == 1500
