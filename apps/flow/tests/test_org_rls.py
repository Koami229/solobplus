"""Organisation isolation holds for solob_app, and FORCE also binds the table owner.

The flow process itself connects as solob_worker with app.staff=1, because the queue
covers every organisation. A gateway session for one organisation does not.
"""
import os

import psycopg
import pytest
from psycopg.rows import dict_row

from solob_flow.handlers import new_id
from solob_flow.service import connect

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def test_project_rows_stay_inside_the_organisation(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as conn:
        owner = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'rls.owner@example.org','x','Owner','admin','core')""",
            (owner,),
        )
        for org, title in (("org_rls_a", "Dossier A"), ("org_rls_b", "Dossier B")):
            conn.execute(
                """INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
                   VALUES (%s,%s,%s,'BJ','business','rls@example.org','USD', FALSE)""",
                (org, owner, title),
            )
            conn.execute(
                """INSERT INTO business_projects
                   (id, organization_id, client_user_id, title, service_mode, service_category, status, description,
                    deliverables_spec, acceptance_criteria, target_languages_json, amount_minor, estimated_amount_minor, currency)
                   VALUES (%s,%s,%s,%s,'MANAGED_PROJECT','MULTILINGUAL_DATA_PREP','SUBMITTED','d','d','d','[]'::jsonb,0,0,'USD')""",
                (new_id("prj"), org, owner, title),
            )
        conn.execute("SET ROLE solob_migrator")
        conn.execute("SELECT set_config('app.staff', '0', false), set_config('app.org_id', '', false)")
        forced = conn.execute("SELECT COUNT(*) AS n FROM business_projects WHERE title LIKE 'Dossier %'").fetchone()["n"]
        assert forced == 0
        conn.execute("RESET ROLE")
        conn.execute("SET ROLE solob_app")
        conn.execute("SELECT set_config('app.org_id', 'org_rls_a', false), set_config('app.staff', '0', false)")
        seen = [row["title"] for row in conn.execute("SELECT title FROM business_projects ORDER BY title").fetchall()]
        assert seen == ["Dossier A"]
        conn.execute("SELECT set_config('app.staff', '1', false)")
        both = conn.execute("SELECT COUNT(*) AS n FROM business_projects WHERE title LIKE 'Dossier %'").fetchone()["n"]
        assert both == 2
    with connect(db_url) as conn:
        who = conn.execute(
            "SELECT current_user AS u, current_setting('app.staff', true) AS staff, current_setting('app.queue', true) AS queue"
        ).fetchone()
        assert who["u"] == "solob_worker"
        assert who["staff"] == "0"
        assert who["queue"] == "1"
        assert conn.execute("SELECT COUNT(*) AS n FROM business_projects WHERE title LIKE 'Dossier %'").fetchone()["n"] == 2
        with pytest.raises(psycopg.Error):
            conn.execute(
                """INSERT INTO business_projects
                   (id, organization_id, client_user_id, title, service_mode, service_category, status, description,
                    deliverables_spec, acceptance_criteria, target_languages_json, amount_minor, estimated_amount_minor, currency)
                   VALUES (%s,'org_rls_a',%s,'Hors session','MANAGED_PROJECT','MULTILINGUAL_DATA_PREP','SUBMITTED','d','d','d','[]'::jsonb,0,0,'USD')""",
                (new_id("prj"), owner),
            )


def test_two_organisations_cannot_read_each_other(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as conn:
        owner = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,'iso.owner@example.org','x','Owner','admin','core')""",
            (owner,),
        )
        for org in ("org_iso_a", "org_iso_b"):
            conn.execute(
                """INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
                   VALUES (%s,%s,%s,'BJ','business','iso@example.org','USD', FALSE)""",
                (org, owner, org),
            )
            run = new_id("flw")
            conn.execute(
                """INSERT INTO workflow_runs
                   (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key, org_id)
                   VALUES (%s,'staffing_application',1,'public_inquiry',%s,'running','intake','{}'::jsonb,%s,%s)""",
                (run, org, "iso:" + org, org),
            )
            conn.execute(
                """INSERT INTO finance_documents (id, kind, source_text, submitted_by, org_id)
                   VALUES (%s,'payable','texte',%s,%s)""",
                (new_id("fin"), owner, org),
            )
        conn.execute("SET ROLE solob_app")
        conn.execute("SELECT set_config('app.staff', '0', false), set_config('app.org_id', 'org_iso_a', false)")
        runs = conn.execute("SELECT org_id FROM workflow_runs WHERE idempotency_key LIKE 'iso:%'").fetchall()
        docs = conn.execute("SELECT org_id FROM finance_documents WHERE org_id LIKE 'org_iso_%'").fetchall()
        assert [row["org_id"] for row in runs] == ["org_iso_a"]
        assert [row["org_id"] for row in docs] == ["org_iso_a"]
        conn.execute("SELECT set_config('app.org_id', 'org_iso_b', false)")
        assert conn.execute("SELECT COUNT(*) AS n FROM workflow_runs WHERE idempotency_key LIKE 'iso:%'").fetchone()["n"] == 1
        conn.execute("SELECT set_config('app.org_id', '', false)")
        assert conn.execute("SELECT COUNT(*) AS n FROM workflow_runs WHERE idempotency_key LIKE 'iso:%'").fetchone()["n"] == 0
        conn.execute("RESET ROLE")
        conn.execute("SET ROLE solob_migrator")
        conn.execute("SELECT set_config('app.staff', '0', false), set_config('app.org_id', '', false)")
        assert conn.execute("SELECT COUNT(*) AS n FROM workflow_runs WHERE idempotency_key LIKE 'iso:%'").fetchone()["n"] == 0


def test_database_refuses_self_approval_and_admin_on_finance(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as conn:
        asker = new_id("usr")
        admin = new_id("usr")
        finance = new_id("usr")
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar) VALUES
               (%s,'asker.sep@example.org','x','A','org_client','business'),
               (%s,'admin.sep@example.org','x','B','admin','core'),
               (%s,'finance.sep@example.org','x','C','finance','core')""",
            (asker, admin, finance),
        )
        run = new_id("flw")
        conn.execute(
            """INSERT INTO workflow_runs
               (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
               VALUES (%s,'finance_document',1,'finance_document',%s,'waiting_human','finance_amount','{}'::jsonb,%s)""",
            (run, run, "sep:" + run),
        )
        conn.execute("SET ROLE solob_worker")
        conn.execute("SELECT set_config('app.staff', '0', false), set_config('app.queue', '1', false), set_config('app.org_id', '', false)")
        with pytest.raises(psycopg.Error, match="SELF_APPROVAL_FORBIDDEN"):
            conn.execute(
                """INSERT INTO human_tasks (id, instance_id, step, status, decided_by, requester_id, decided_at)
                   VALUES (%s,%s,'finance_amount','approved',%s,%s,now())""",
                (new_id("apr"), run, asker, asker),
            )
        with pytest.raises(psycopg.Error, match="FINANCE_ROLE_REQUIRED"):
            conn.execute(
                """INSERT INTO human_tasks (id, instance_id, step, status, decided_by, requester_id, decided_at)
                   VALUES (%s,%s,'finance_amount','approved',%s,%s,now())""",
                (new_id("apr"), run, admin, asker),
            )
        conn.execute(
            """INSERT INTO human_tasks (id, instance_id, step, status, decided_by, requester_id, decided_at)
               VALUES (%s,%s,'finance_amount','approved',%s,%s,now())""",
            (new_id("apr"), run, finance, asker),
        )


def test_org_migration_rollback_restores_the_policy(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as conn:
        try:
            with conn.transaction():
                conn.execute("DROP POLICY IF EXISTS workflow_org ON workflow_runs")
                gone = conn.execute(
                    "SELECT COUNT(*) AS n FROM pg_policies WHERE policyname='workflow_org' AND tablename='workflow_runs'"
                ).fetchone()["n"]
                assert gone == 0
                raise RuntimeError("rollback")
        except RuntimeError:
            pass
        back = conn.execute(
            "SELECT COUNT(*) AS n FROM pg_policies WHERE policyname='workflow_org' AND tablename='workflow_runs'"
        ).fetchone()["n"]
        assert back == 1
