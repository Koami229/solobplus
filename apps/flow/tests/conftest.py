import os
from pathlib import Path

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("FLOW_WORKER", "0")

import pytest

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = [
    ROOT / "db/migrations/001_initial_schema.sql",
    ROOT / "db/migrations/002_security_hardening.sql",
    ROOT / "db/migrations/003_bootstrap_singleton.sql",
    ROOT / "db/migrations/004_public_inquiries.sql",
    ROOT / "db/migrations/012_flow_engine.sql",
    ROOT / "db/migrations/013_staffing_finance_access.sql",
    ROOT / "db/migrations/014_sales_flow.sql",
    ROOT / "db/migrations/015_architecture_names.sql",
    ROOT / "db/migrations/016_org_rls_roles.sql",
    ROOT / "db/migrations/017_ai_calls.sql",
    ROOT / "db/migrations/018_force_rls_runtime_roles.sql",
    ROOT / "db/migrations/019_flow_amount_revisions.sql",
    ROOT / "db/migrations/020_audit_append_only.sql",
    ROOT / "db/migrations/021_sales_crm.sql",
    ROOT / "db/migrations/022_staffing_complete.sql",
    ROOT / "db/migrations/023_finance_flows.sql",
    ROOT / "db/migrations/024_support_purchasing.sql",
    ROOT / "db/migrations/025_org_isolation.sql",
    ROOT / "db/migrations/026_notifications.sql",
    ROOT / "db/migrations/027_architecture_roles.sql",
]
GRADER = ROOT / "apps/grading/build/solob-grade"


def _statements(sql: str) -> list[str]:
    text = "\n".join(ln for ln in sql.splitlines() if not ln.strip().startswith("--"))
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    dollar = None
    while i < len(text):
        if dollar:
            if text.startswith(dollar, i):
                buf.append(dollar)
                i += len(dollar)
                dollar = None
            else:
                buf.append(text[i])
                i += 1
            continue
        if text[i] == "$":
            end = text.find("$", i + 1)
            tag = text[i + 1:end] if end != -1 else ""
            if end != -1 and (tag == "" or tag.replace("_", "").isalnum()):
                dollar = text[i:end + 1]
                buf.append(dollar)
                i = end + 1
                continue
        if text[i] == ";":
            stmt = "".join(buf).strip()
            if stmt:
                parts.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(text[i])
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


@pytest.fixture(scope="session")
def db_url():
    admin = os.environ.get("TEST_DATABASE_ADMIN_URL")
    if not admin:
        pytest.skip("TEST_DATABASE_ADMIN_URL unset")
    import psycopg
    name = "solob_flow_" + os.urandom(4).hex()
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    base, _, _db = admin.rpartition("/")
    url = f"{base}/{name}"
    with psycopg.connect(url, autocommit=True) as conn:
        for path in MIGRATIONS:
            for stmt in _statements(path.read_text()):
                conn.execute(stmt)
    if GRADER.is_file():
        os.environ["GRADER_BIN"] = str(GRADER)
    yield url
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
