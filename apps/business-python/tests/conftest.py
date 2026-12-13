"""Database and the business process under test (Python in-process, or the Java service)."""
from __future__ import annotations
import glob
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[3]
JAVA = ROOT / "apps/business"
DRIVERS = Path(__file__).resolve().parent / "java"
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


def impl() -> str:
    return os.environ.get("SOLOB_BUSINESS_IMPL", "python")


@pytest.fixture(scope="session")
def java_cp(tmp_path_factory):
    if impl() != "java":
        return None
    # The distro Maven binds compiler plugin 3.1, which cannot read release=21. Pin the plugins here so the harness does not depend on that default.
    subprocess.run(
        ["mvn", "-B", "-DskipTests",
         "org.apache.maven.plugins:maven-compiler-plugin:3.13.0:compile",
         "org.apache.maven.plugins:maven-dependency-plugin:3.8.1:copy-dependencies",
         "-DoutputDirectory=target/lib"],
        cwd=JAVA, check=True,
    )
    out = tmp_path_factory.mktemp("drivers")
    jars = glob.glob(str(JAVA / "target/lib/*.jar"))
    cp = os.pathsep.join([str(JAVA / "target/classes"), str(out), *jars])
    subprocess.run(["javac", "--class-path", cp, "-d", str(out), *glob.glob(str(DRIVERS / "*.java"))], check=True)
    return cp


@pytest.fixture(scope="session")
def database():
    admin = os.environ.get("TEST_DATABASE_ADMIN_URL")
    if not admin:
        pytest.skip("TEST_DATABASE_ADMIN_URL unset")
    import psycopg
    name = "solob_biz_" + os.urandom(4).hex()
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url = admin.rpartition("/")[0] + "/" + name
    with psycopg.connect(url, autocommit=True) as conn:
        for path in MIGRATIONS:
            for stmt in _statements(path.read_text()):
                conn.execute(stmt)
    yield url
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE "{name}"')


@pytest.fixture(scope="session")
def business(database, java_cp, tmp_path_factory):
    storage = tmp_path_factory.mktemp("store")
    secret = "k" * 40
    if impl() == "java":
        env = os.environ.copy()
        env.update({
            "DATABASE_URL": database, "SERVICE_SECRET": secret, "PORT": "0",
            "BIND_HOST": "127.0.0.1", "LOCAL_STORAGE_DIR": str(storage), "APP_ENV": "test",
        })
        proc = subprocess.Popen(
            ["java", "-cp", java_cp, "plus.solob.business.RawSecretMain"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line = proc.stdout.readline()
        if not line.startswith("READY "):
            err = proc.stderr.read()
            proc.kill()
            raise RuntimeError(f"Java business did not start: {line!r} {err}")
        port = int(line.split()[1])

        def stop():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    else:
        from solob_business.server import start, stop as stop_py
        httpd = start(database, secret, storage)
        port = httpd.server_address[1]

        def stop():
            stop_py(httpd)
    os.environ["LOCAL_STORAGE_DIR"] = str(storage)
    yield {"url": database, "port": port, "storage": storage, "secret": secret, "impl": impl(), "java_cp": java_cp}
    stop()
