"""The staffing flow against PostgreSQL 16 and the School grader."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from solob_flow.app import create_app
from solob_flow.errors import FlowError
from solob_flow.handlers import new_id
from solob_flow.service import connect, decide_human, set_amount, start_inquiry, submit_test

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")
SECRET = "t" * 40
GRADER = Path(__file__).resolve().parents[2] / "grading" / "build" / "solob-grade"


def passing(code: str) -> dict:
    return {
        "q1": f"Je confirme la langue {code} pour le controle de cette candidature SOLOB aujourd'hui.",
        "q2": "Le moteur school corrige ce controle automatique de la candidature de staffing.",
    }


def add_inquiry(conn, email, languages, name="Kofi Mensah"):
    iid = "inq_" + os.urandom(4).hex()
    conn.execute(
        """INSERT INTO public_inquiries
           (id, kind, service, full_name, email, organization, availability, skills, languages, message)
           VALUES (%s,'talent','staffing',%s,%s,'Cotonou','plein','Relecture',%s,'Candidature de test pour le flux.')""",
        (iid, name, email, languages),
    )
    return iid


def reviewer(conn, email):
    uid = new_id("usr")
    conn.execute(
        """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
           VALUES (%s,%s,'x','Revue Humaine','reviewer','business')""",
        (uid, email),
    )
    return {"id": uid, "role": "reviewer", "email": email}


def finance(conn, email):
    uid = new_id("usr")
    conn.execute(
        """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
           VALUES (%s,%s,'x','Compta','finance','core')""",
        (uid, email),
    )
    return {"id": uid, "role": "finance", "email": email}


def admin(conn, email):
    uid = new_id("usr")
    conn.execute(
        """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
           VALUES (%s,%s,'x','Admin','admin','core')""",
        (uid, email),
    )
    return {"id": uid, "role": "admin", "email": email}


CHECKLIST = {"checklist_contract": True, "checklist_consent": True, "checklist_payment": True}


def open_the_test(conn, inst, actor):
    opened = decide_human(conn, inst, "approve", "", actor)
    assert opened["step"] == "await_test"
    return opened


def to_finance(conn, inst, actor):
    reviewed = decide_human(conn, inst, "approve", "", actor)
    assert reviewed["step"] == "interview"
    booked = decide_human(conn, inst, "approve", "Créneau proposé par le recruteur.", actor)
    assert booked["step"] == "human_review"
    held = decide_human(conn, inst, "approve", "", actor)
    assert held["step"] == "finance_amount"
    return held


def tasks_for(conn, instance_id: str) -> int:
    uid = conn.execute("SELECT context->>'talent_user_id' AS u FROM workflow_runs WHERE id=%s", (instance_id,)).fetchone()["u"]
    if not uid:
        return 0
    return conn.execute("SELECT COUNT(*) AS n FROM business_tasks WHERE assigned_contributor_id=%s", (uid,)).fetchone()["n"]


def test_refusal_keeps_the_person_off_a_mission_and_states_the_reason(db_url):
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "kofi.flow@example.org", "fon")
        token = "t" * 40
        first = start_inquiry(conn, iid, token)
        again = start_inquiry(conn, iid, token)
        assert first["instanceId"] == again["instanceId"]
        assert first["step"] == "offer_review"
        assert conn.execute("SELECT COUNT(*) AS n FROM workflow_runs WHERE subject_id=%s", (iid,)).fetchone()["n"] == 1
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='approval.amount.staffing_mission_xof'").fetchone()["value_text"] is None
        for key in ("approval.amount.procurement_xof", "approval.amount.finance_payout_xof"):
            assert conn.execute("SELECT value_text FROM flow_config WHERE key=%s", (key,)).fetchone()["value_text"] is None
        inst = first["instanceId"]
        actor = reviewer(conn, "revue.flow@example.org")
        open_the_test(conn, inst, actor)
        scored = submit_test(conn, inst, token, {"q1": "non", "q2": "non"})
        assert scored["languageVerified"] is False
        assert scored["step"] == "await_test"
        assert scored["attemptsRemaining"] == 1
        assert conn.execute("SELECT COUNT(*) AS n FROM flow_attempts WHERE instance_id=%s", (inst,)).fetchone()["n"] == 1
        with pytest.raises(FlowError) as caught:
            decide_human(conn, inst, "approve", "", actor)
        assert caught.value.code == "NOT_WAITING_HUMAN"
        assert tasks_for(conn, inst) == 0
        again = submit_test(conn, inst, token, {"q1": "non", "q2": "non"})
        assert again["status"] == "rejected"
        assert again["attemptsUsed"] == 2
        note = conn.execute(
            """SELECT n.message FROM notifications n
               JOIN users u ON u.id=n.user_id
               WHERE u.email='kofi.flow@example.org' AND n.category='APPLICATION_REJECTED'"""
        ).fetchone()
        assert "deux tentatives" in note["message"]
        assert tasks_for(conn, inst) == 0


def test_passing_check_then_approval_creates_one_internal_mission_without_an_amount(db_url):
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "ama.flow@example.org", "Français, fon", "Ama K")
        token = "u" * 40
        started = start_inquiry(conn, iid, token)
        assert started["step"] == "offer_review"
        inst = started["instanceId"]
        code = conn.execute("SELECT context->>'language_code' AS c FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["c"]
        assert code == "fra"
        actor = reviewer(conn, "revue2.flow@example.org")
        open_the_test(conn, inst, actor)
        scored = submit_test(conn, inst, token, passing(code))
        assert scored["step"] == "test_review" and scored["languageVerified"] is True
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert "answers" not in ctx
        assert "Résumé cité" in ctx["cv_summary"] or "Aucun CV" in ctx["cv_summary"]
        assert "Aucun tarif" in ctx["offer_text"]
        held = to_finance(conn, inst, actor)
        assert held["step"] == "finance_amount"
        assert held["status"] == "waiting_human"
        assert tasks_for(conn, inst) == 0
        boss = admin(conn, "admin.flow@example.org")
        with pytest.raises(FlowError) as denied:
            decide_human(conn, inst, "approve", "", boss)
        assert denied.value.code == "FINANCE_ROLE_REQUIRED"
        set_amount(conn, inst, 1500, boss)
        payer = finance(conn, "finance.flow@example.org")
        waiting = decide_human(conn, inst, "approve", "", payer)
        assert waiting["step"] == "onboarding"
        decided = decide_human(conn, inst, "approve", "", actor, CHECKLIST)
        again = decide_human(conn, inst, "approve", "", actor, CHECKLIST)
        assert decided["status"] == "completed"
        assert again["taskId"] == decided["taskId"]
        assert tasks_for(conn, inst) == 1
        task = conn.execute("SELECT * FROM business_tasks WHERE id=%s", (decided["taskId"],)).fetchone()
        assert task["status"] == "ASSIGNED" and task["language_code"] == "fra"
        assert task["amount_minor"] == 1500 and task["currency"] == "USD"
        comp = conn.execute(
            "SELECT amount_minor, provider_mode, currency, approved_by_user_id FROM compensation_records WHERE task_id=%s",
            (task["id"],),
        ).fetchone()
        assert comp["amount_minor"] == 1500 and comp["provider_mode"] == "DISABLED_NO_LIVE_TRANSFER"
        assert comp["currency"] == "USD" and comp["approved_by_user_id"] == payer["id"]
        ctx = conn.execute("SELECT context FROM workflow_runs WHERE id=%s", (inst,)).fetchone()["context"]
        assert ctx["currency"] == "USD" and ctx["finance_approved_by"] == payer["id"]
        for key in (
            "approval.amount.staffing_mission_xof",
            "approval.amount.staffing_mission_usd",
            "approval.amount.sales_proposal_usd",
            "approval.amount.expense_usd",
        ):
            assert conn.execute("SELECT value_text FROM flow_config WHERE key=%s", (key,)).fetchone()["value_text"] is None
        assert conn.execute(
            "SELECT passed FROM talent_assessments WHERE talent_user_id=%s AND language_code='fra'",
            (ctx["talent_user_id"],),
        ).fetchone()["passed"] is True
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM school_exercise_submissions WHERE student_user_id=%s",
            (ctx["talent_user_id"],),
        ).fetchone()["n"] == 1
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM step_jobs WHERE instance_id=%s AND status<>'done'",
            (inst,),
        ).fetchone()["n"] == 0


def test_pool_keeps_the_person_without_a_mission(db_url):
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "vivier.flow@example.org", "fon", "Vivier")
        token = "p" * 40
        started = start_inquiry(conn, iid, token)
        actor = reviewer(conn, "revue.vivier.flow@example.org")
        open_the_test(conn, started["instanceId"], actor)
        code = conn.execute("SELECT context->>'language_code' AS c FROM workflow_runs WHERE id=%s", (started["instanceId"],)).fetchone()["c"]
        submit_test(conn, started["instanceId"], token, passing(code))
        decide_human(conn, started["instanceId"], "approve", "", actor)
        held = decide_human(conn, started["instanceId"], "approve", "Créneau proposé par le recruteur.", actor)
        assert held["step"] == "human_review"
        parked = decide_human(conn, started["instanceId"], "pool", "Profil à revoir plus tard.", actor)
        assert parked["step"] == "vivier"
        assert tasks_for(conn, started["instanceId"]) == 0
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='staffing.offer.rate_usd'").fetchone()["value_text"] is None
        assert conn.execute("SELECT value_text FROM flow_config WHERE key='staffing.interview.calendar'").fetchone()["value_text"] is None


def test_account_conflict_cannot_be_assigned(db_url):
    with connect(db_url) as conn:
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES ('usr_student_flow','student.flow@example.org','x','Eleve','student','school')"""
        )
        iid = add_inquiry(conn, "student.flow@example.org", "fon", "Eleve")
        started = start_inquiry(conn, iid, "v" * 40)
        assert started["step"] == "offer_review"
        actor = reviewer(conn, "revue3.flow@example.org")
        held = decide_human(conn, started["instanceId"], "approve", "", actor)
        assert held["step"] == "human_review"
        with pytest.raises(FlowError) as caught:
            decide_human(conn, started["instanceId"], "approve", "", actor)
        assert caught.value.code == "UNVERIFIED_LANGUAGE_PROFICIENCY"
        assert tasks_for(conn, started["instanceId"]) == 0


def test_metrics_expose_counts_without_dossier_text(db_url):
    client = TestClient(create_app(db_url, SECRET, start_worker=False))
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "solob_flow_up 1" in res.text
    assert "solob_step_jobs_dead" in res.text
    assert "solob_step_jobs_pending" in res.text
    assert "solob_human_wait_oldest_seconds" in res.text
    assert "solob_ai_calls" in res.text
    assert "solob_ai_duration_ms" in res.text
    assert "solob_ai_cost" not in res.text
    assert "@" not in res.text
    live = client.get("/healthz")
    assert live.status_code == 200 and live.json()["check"] == "live"
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["service"] == "solob-flow"
    echoed = client.get("/healthz", headers={"x-solob-request-id": "abcdef0123456789"})
    assert echoed.headers["x-solob-request-id"] == "abcdef0123456789"
    ignored = client.get("/healthz", headers={"x-solob-request-id": "secret-looking-value-should-not-pass"})
    assert ignored.headers["x-solob-request-id"] != "secret-looking-value-should-not-pass"
    assert len(ignored.headers["x-solob-request-id"]) == 16


def test_http_requires_the_service_secret_and_start_is_idempotent(db_url):
    client = TestClient(create_app(db_url, SECRET, start_worker=False))
    assert client.get("/health").json()["service"] == "solob-flow"
    assert client.post("/v1/inquiries/nope/start", json={"accessToken": "t" * 40}).status_code == 401
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "api.flow@example.org", "yor")
    headers = {"x-solob-service-secret": SECRET}
    body = {"accessToken": "w" * 48}
    first = client.post(f"/v1/inquiries/{iid}/start", json=body, headers=headers)
    second = client.post(f"/v1/inquiries/{iid}/start", json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["instanceId"] == second.json()["instanceId"]
    assert first.json()["step"] == "offer_review"


def test_a_failed_grader_does_not_verify_the_language_and_a_retry_can(db_url, monkeypatch):
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "retry.flow@example.org", "wol")
        token = "z" * 40
        started = start_inquiry(conn, iid, token)
        actor = reviewer(conn, "revue.retry.flow@example.org")
        open_the_test(conn, started["instanceId"], actor)

        def down(*_a, **_k):
            raise FlowError(503, "GRADER_UNAVAILABLE", "down")

        monkeypatch.setattr("solob_flow.grading.grade_in_process", down)
        with pytest.raises(FlowError):
            submit_test(conn, started["instanceId"], token, passing("wol"))
        assert conn.execute(
            "SELECT current_step FROM workflow_runs WHERE id=%s",
            (started["instanceId"],),
        ).fetchone()["current_step"] == "record_result"
        monkeypatch.undo()
        scored = submit_test(conn, started["instanceId"], token, passing("wol"))
        assert scored["languageVerified"] is True
