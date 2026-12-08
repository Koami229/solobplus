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
]
GRADER = ROOT / "apps/grading/build/solob-grade"


def _statements(sql: str) -> list[str]:
    lines = [ln for ln in sql.splitlines() if not ln.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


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
