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
        who = conn.execute("SELECT current_user AS u, current_setting('app.staff', true) AS staff").fetchone()
        assert who["u"] == "solob_worker"
        assert who["staff"] == "1"
        assert conn.execute("SELECT COUNT(*) AS n FROM business_projects WHERE title LIKE 'Dossier %'").fetchone()["n"] == 2
