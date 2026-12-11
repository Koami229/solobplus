"""Notices stay simulated until SMTP credentials exist. No message leaves the process."""
import os

import pytest

from solob_flow.mailer import mailer_from_env
from solob_flow.notify import deliver
from solob_flow.service import connect

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")


def test_production_without_smtp_does_not_open_a_connection(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("MAIL_TRANSPORT", "simulate")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_USERNAME", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)

    def refused(*_a, **_k):
        raise AssertionError("SMTP was opened")

    monkeypatch.setattr("smtplib.SMTP", refused)
    assert mailer_from_env().send("personne@example.org", "Sujet", "Corps") == "simulated"


def test_a_notice_is_recorded_and_an_opt_out_blocks_the_email(db_url, monkeypatch):
    monkeypatch.setenv("MAIL_TRANSPORT", "simulate")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    with connect(db_url) as conn:
        uid = "usr_notice_" + os.urandom(3).hex()
        conn.execute(
            """INSERT INTO users (id, email, password_hash, full_name, role, pillar)
               VALUES (%s,%s,'x','Notice','finance','core')""",
            (uid, uid + "@example.org"),
        )
        assert deliver(conn, "amount_modified", ("finance",)) >= 1
        row = conn.execute(
            "SELECT status FROM notice_dispatches WHERE user_id=%s",
            (uid,),
        ).fetchone()
        assert row["status"] == "simulated"
        conn.execute(
            "INSERT INTO notification_opt_outs (id, user_id) VALUES (%s,%s)",
            ("opt_" + uid, uid),
        )
        deliver(conn, "amount_modified", ("finance",))
        statuses = [
            r["status"]
            for r in conn.execute(
                "SELECT status FROM notice_dispatches WHERE user_id=%s ORDER BY created_at",
                (uid,),
            ).fetchall()
        ]
        assert statuses[-1] == "opt_out"
