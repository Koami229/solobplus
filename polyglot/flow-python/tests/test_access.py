"""Passwordless staffing access. The code is never a password, and the reply does not say if the address exists."""
import os

import pytest
from fastapi.testclient import TestClient

from solob_flow.access import GENERIC_CODE, GENERIC_REQUEST, redeem_code, request_code
from solob_flow.app import create_app
from solob_flow.errors import FlowError
from solob_flow.mailer import LogMailer
from solob_flow.service import connect, start_inquiry


def add_inquiry(conn, email, languages):
    iid = "inq_" + os.urandom(4).hex()
    conn.execute(
        """INSERT INTO public_inquiries
           (id, kind, service, full_name, email, organization, availability, skills, languages, message)
           VALUES (%s,'talent','staffing','Suivi',%s,'Cotonou','plein','Relecture',%s,'Candidature de test pour le flux.')""",
        (iid, email, languages),
    )
    return iid

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_ADMIN_URL"), reason="TEST_DATABASE_ADMIN_URL unset")
SECRET = "a" * 40


def _code_for(conn, email: str) -> str:
    body = conn.execute(
        "SELECT body FROM flow_outbox WHERE to_email=%s ORDER BY created_at DESC LIMIT 1",
        (email,),
    ).fetchone()["body"]
    return body.split(" : ", 1)[1].splitlines()[0].strip()


def test_unknown_address_and_known_address_get_the_same_reply(db_url):
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "suivi.flow@example.org", "fon")
        start_inquiry(conn, iid, "s" * 40)
        unknown = request_code(conn, "personne.flow@example.org", "ip-a", LogMailer())
        known = request_code(conn, "Suivi.Flow@example.org", "ip-a", LogMailer())
        assert unknown["message"] == known["message"] == GENERIC_REQUEST
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM flow_outbox WHERE to_email='personne.flow@example.org'"
        ).fetchone()["n"] == 0
        code = _code_for(conn, "suivi.flow@example.org")
        opened = redeem_code(conn, "suivi.flow@example.org", code, "ip-a")
        assert opened["sessionToken"]
        with pytest.raises(FlowError) as caught:
            redeem_code(conn, "suivi.flow@example.org", code, "ip-a")
        assert caught.value.code == "CODE_REJECTED"
        assert caught.value.message == GENERIC_CODE
        for _ in range(5):
            with pytest.raises(FlowError):
                redeem_code(conn, "suivi.flow@example.org", "00000000", "ip-lock")
        with pytest.raises(FlowError) as locked:
            redeem_code(conn, "suivi.flow@example.org", "00000000", "ip-fresh")
        assert locked.value.message == GENERIC_CODE


def test_http_access_does_not_require_a_user_and_hides_the_session_token_from_the_page_contract(db_url):
    client = TestClient(create_app(db_url, SECRET, start_worker=False))
    denied = client.post("/v1/access/request", json={"email": "x@example.org", "clientKey": "ip"})
    assert denied.status_code == 401
    headers = {"x-solob-service-secret": SECRET}
    with connect(db_url) as conn:
        iid = add_inquiry(conn, "http.suivi@example.org", "yor")
        start_inquiry(conn, iid, "h" * 40)
    first = client.post("/v1/access/request", json={"email": "http.suivi@example.org", "clientKey": "ip-h"}, headers=headers)
    assert first.status_code == 200
    assert first.json()["message"] == GENERIC_REQUEST
    assert "sessionToken" not in first.json()
