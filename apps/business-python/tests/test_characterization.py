"""The cases covered by the Java mvn test suite, driven over HTTP and the pure scorers.

SOLOB_BUSINESS_IMPL=java runs them against BusinessServer. The default runs them against
the Python port. Retire the Java process only after both pass.
"""
from __future__ import annotations
import json
import os
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest

from solob_business.matching import score as py_score
from solob_business.secrets import DEV_ONLY_SERVICE_SECRET, resolve_service_secret

SECRET = "k" * 40


def _score(business, targets, dialects, verified, claimed, cand_dialects, skills, status, hours):
    payload = {
        "targets": targets, "dialectTargets": dialects, "verified": verified, "claimed": claimed,
        "dialects": cand_dialects, "skills": skills, "status": status, "hours": hours,
    }
    if business["impl"] == "java":
        proc = subprocess.run(
            ["java", "-cp", business["java_cp"], "plus.solob.business.MatchMain"],
            input=json.dumps(payload), text=True, capture_output=True, check=True,
        )
        return json.loads(proc.stdout)
    return py_score(targets, dialects, {
        "verified_languages": verified, "claimed_languages": claimed, "dialects": cand_dialects,
        "passed_domain_skills": skills, "availability_status": status, "hours_per_week": hours,
    })


def _secret(business, raw, env):
    if business["impl"] == "java":
        proc = subprocess.run(
            ["java", "-cp", business["java_cp"], "plus.solob.business.SecretMain"],
            input=json.dumps({"raw": raw, "env": env}), text=True, capture_output=True, check=True,
        )
        line = proc.stdout.strip()
        if line == "ERR":
            raise RuntimeError("rejected")
        return line.split("\t", 1)[1]
    return resolve_service_secret(raw, env)


def test_full_verified_match_scores_100(business):
    r = _score(business, ["FON"], ["gun"], ["fon"], ["fon"], ["Gun-gbe"], ["QA"], "AVAILABLE", 20)
    assert r["score"] == 100.0
    assert r["eligible"] is True
    assert r["reasons"][0] == "Verified assessment passed for language(s): FON"
    assert "Dialect match: gun" in r["reasons"]


def test_claimed_but_unverified_is_ineligible(business):
    r = _score(business, ["fon", "yor"], [], [], ["Fon"], [], [], "PARTIALLY_AVAILABLE", 30)
    assert r["score"] == 18.0
    assert r["eligible"] is False
    assert "[FON] are UNVERIFIED" in r["reasons"][0]
    assert r["unverified"] == ["fon"]


def test_partial_and_rounding(business):
    r = _score(business, ["fon", "yor", "dendi"], ["x"], ["yor"], ["yor"], ["y"], ["ASR"], "AVAILABLE", 5)
    assert r["score"] == 46.3
    assert r["eligible"] is True


def test_no_targets_defaults(business):
    r = _score(business, [], [], [], [], [], [], "UNAVAILABLE", 40)
    assert r["score"] == 58.0
    assert r["eligible"] is True
    assert r["reasons"][0].startswith("No verified match")


def test_service_secret_rules(business):
    good = "s" * 32
    assert _secret(business, good, "production") == good
    assert _secret(business, None, "development") == DEV_ONLY_SERVICE_SECRET
    assert len(DEV_ONLY_SERVICE_SECRET) >= 32
    for raw, env in ((None, "production"), ("", None), ("short", "development"), ("x" * 31, "production"),
                     ("changeme" * 5, "production"), (None, "staging")):
        with pytest.raises(RuntimeError):
            _secret(business, raw, env)


def call(business, method, path, body, uid, role, secret=SECRET):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", business["port"], timeout=15)
    headers = {}
    if secret is not None:
        headers["x-solob-service-secret"] = secret
    if uid is not None:
        headers["x-solob-user-id"] = uid
        headers["x-solob-user-role"] = role
        headers["x-solob-user-email"] = "c@e.org" if role else ""
    data = None if body is None else body.encode()
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read().decode()
    status = resp.status
    conn.close()
    return status, raw


def act(business, expect, uid, role, payload, secret=SECRET):
    status, raw = call(business, "POST", "/actions", payload, uid, role, secret)
    assert status == expect, raw
    return json.loads(raw) if raw else {}


def get(business, expect, path, uid, role):
    status, raw = call(business, "GET", path, None, uid, role)
    assert status == expect, raw
    return json.loads(raw) if raw else {}


def post(business, path, body, uid, role, secret=SECRET):
    return call(business, "POST", path, body, uid, role, secret)


def count(business, sql, *args):
    with psycopg.connect(business["url"]) as conn:
        return conn.execute(sql, args).fetchone()[0]


def mk_user(business, role):
    uid = "usr_" + uuid.uuid4().hex[:12]
    with psycopg.connect(business["url"], autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (id,email,password_hash,full_name,role,pillar) VALUES (%s,%s,'x','T',%s,'business')",
            (uid, uid + "@e.org", role),
        )
    return uid


def project(title, budget):
    return (
        '{"organizationName":"Acme AI","title":"%s","serviceMode":"MANAGED_PROJECT","serviceCategory":"TRANSLATION_LINGUISTIC_VALIDATION",'
        '"description":"d","deliverablesSpec":"spec","acceptanceCriteria":"crit","targetLanguages":["fon","yor"],"budgetAmountCents":%d}'
        % (title, budget)
    )


@pytest.fixture(scope="module")
def people(business):
    return {
        "client": mk_user(business, "org_client"),
        "client2": mk_user(business, "org_client"),
        "op": mk_user(business, "operator"),
        "contrib": mk_user(business, "contributor"),
        "contrib2": mk_user(business, "contributor"),
        "reviewer": mk_user(business, "reviewer"),
        "reviewer2": mk_user(business, "reviewer"),
    }


def new_project(business, client):
    body = project("Corpus Fon " + uuid.uuid4().hex[:8], 50000)
    body = body.replace("{", '{"action":"create_project",', 1)
    return act(business, 201, client, "org_client", body)["project"]["id"]


def verify(business, op, user, lang):
    act(business, 201, op, "operator", json.dumps({
        "action": "record_assessment", "talentUserId": user, "assessmentType": "LANGUAGE_PROFICIENCY",
        "languageCode": lang, "skillName": "Oral", "score": 88,
    }))


def task(business, op, pid, contributor, reviewer, lang):
    payload = {
        "action": "create_assign_task", "projectId": pid, "title": "Transcribe", "instructions": "Do it",
        "languageCode": lang, "assignedContributorId": contributor, "compensationCents": 1200,
    }
    if reviewer is not None:
        payload["assignedReviewerId"] = reviewer
    return act(business, 201, op, "operator", json.dumps(payload))["task"]["id"]


def test_health(business):
    status, raw = call(business, "GET", "/health", None, None, None, secret=None)
    assert status == 200
    body = json.loads(raw)
    assert body["ok"] is True
    assert body["service"] == ("business-java" if business["impl"] == "java" else "business-python")
    if business["impl"] != "java":
        status, raw = call(business, "GET", "/healthz", None, None, None, secret=None)
        assert status == 200 and json.loads(raw)["check"] == "live"
        status, raw = call(business, "GET", "/readyz", None, None, None, secret=None)
        assert status == 200 and json.loads(raw)["database"] == "up"
        status, raw = call(business, "GET", "/metrics", None, None, None, secret=None)
        assert status == 200 and "solob_business_up 1" in raw and "@" not in raw


def test_rejects_bad_service_secret(business):
    status, _ = post(business, "/projects", project("Corpus Fon", 1000), "u", "org_client", secret=None)
    assert status == 401
    status, raw = post(business, "/projects", "{}", "u", "org_client", secret="x" * 40)
    assert json.loads(raw)["error"]["code"] == "SERVICE_UNAUTHENTICATED"
    _extra_empty_secret_is_rejected(business)


def _extra_empty_secret_is_rejected(business):
    if business["impl"] == "java":
        env = os.environ.copy()
        env.update({
            "DATABASE_URL": business["url"], "SERVICE_SECRET": "", "PORT": "0", "BIND_HOST": "127.0.0.1",
            "LOCAL_STORAGE_DIR": str(business["storage"]), "APP_ENV": "test",
        })
        proc = subprocess.Popen(
            ["java", "-cp", business["java_cp"], "plus.solob.business.RawSecretMain"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line = proc.stdout.readline()
        assert line.startswith("READY "), proc.stderr.read()
        port = int(line.split()[1])
        try:
            import http.client
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/projects", b"{}", headers={"x-solob-service-secret": ""})
            resp = conn.getresponse()
            assert resp.status == 401
            resp.read()
            conn.close()
        finally:
            proc.terminate()
    else:
        from solob_business.server import start, stop
        httpd = start(business["url"], "", business["storage"])
        try:
            saved = business["port"]
            business["port"] = httpd.server_address[1]
            status, _ = post(business, "/projects", "{}", None, None, secret="")
            assert status == 401
            business["port"] = saved
        finally:
            stop(httpd)


def test_rbac(business):
    assert post(business, "/projects", project("Corpus Fon", 1000), "u", "contributor")[0] == 403
    assert post(business, "/projects", project("Corpus Fon", 1000), "u", "student")[0] == 403


def test_validation(business):
    uid = mk_user(business, "org_client")
    assert json.loads(post(business, "/projects", project("ab", 10), uid, "org_client")[1])["error"]["code"] == "INVALID_PROJECT_TITLE"
    assert json.loads(post(business, "/projects", project("Corpus", -1), uid, "org_client")[1])["error"]["code"] == "INVALID_BUDGET"
    assert json.loads(post(business, "/projects", project("Corpus", 1).replace("MANAGED_PROJECT", "X"), uid, "org_client")[1])["error"]["code"] == "INVALID_SERVICE_MODE"
    assert json.loads(post(business, "/projects", "{not json", uid, "org_client")[1])["error"]["code"] == "VALIDATION_ERROR"


def test_creates_project_reuses_org_and_audits(business):
    uid = mk_user(business, "org_client")
    status, raw = post(business, "/projects", project("Corpus Fon", 10001), uid, "org_client")
    assert status == 201, raw
    p1 = json.loads(raw)["project"]
    assert p1["status"] == "SUBMITTED"
    assert p1["estimatedCostCents"] == 8501
    p2 = json.loads(post(business, "/projects", project("Corpus Yoruba", 500), uid, "org_client")[1])["project"]
    assert p1["organizationId"] == p2["organizationId"]
    assert count(business, "SELECT verified FROM organizations WHERE owner_user_id=%s", uid) is False
    assert count(business, "SELECT COUNT(*) FROM organizations WHERE owner_user_id=%s", uid) == 1
    assert count(business, "SELECT COUNT(*) FROM audit_events WHERE actor_user_id=%s AND action='PROJECT_REQUEST_CREATED'", uid) == 2


def test_full_lifecycle(business, people):
    client, client2 = people["client"], people["client2"]
    op, contrib, contrib2 = people["op"], people["contrib"], people["contrib2"]
    reviewer, reviewer2 = people["reviewer"], people["reviewer2"]
    pid = new_project(business, client)
    prof = act(business, 200, contrib, "contributor", json.dumps({
        "action": "upsert_talent_profile", "headline": "Fon linguist", "country": "BJ",
        "nativeLanguages": ["FON"], "dialects": ["Gun"], "consentVoiceDataset": True, "targetUserId": op,
    }))
    assert prof["profile"]["user"]["id"] == contrib
    assert prof["profile"]["verificationSummary"]["unverifiedClaimedLanguages"][0] == "fon"
    blocked = act(business, 400, op, "operator", json.dumps({
        "action": "create_assign_task", "projectId": pid, "title": "T", "instructions": "I",
        "languageCode": "fon", "assignedContributorId": contrib, "compensationCents": 10,
    }))
    assert blocked["error"]["code"] == "UNVERIFIED_LANGUAGE_PROFICIENCY"
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='TASK_ASSIGNMENT_BLOCKED_UNVERIFIED_LANGUAGE' AND target_id=%s AND status='DENIED'", pid) == 1
    assert count(business, "SELECT count(*) FROM business_tasks WHERE project_id=%s", pid) == 0
    act(business, 403, contrib, "contributor", json.dumps({
        "action": "record_assessment", "talentUserId": contrib, "assessmentType": "LANGUAGE_PROFICIENCY",
        "languageCode": "fon", "skillName": "x", "score": 99,
    }))
    act(business, 400, op, "operator", json.dumps({
        "action": "record_assessment", "talentUserId": contrib, "assessmentType": "LANGUAGE_PROFICIENCY",
        "languageCode": "fon", "skillName": "x", "score": 101,
    }))
    verify(business, op, contrib, "fon")
    found = [c for c in get(business, 200, "/matches/" + pid, op, "operator")["candidates"] if c["userId"] == contrib]
    assert len(found) == 1
    assert found[0]["eligibleForVerifiedAssignment"] is True
    assert found[0]["matchScore"] == 27.5 + 5 + 10 + 10
    get(business, 403, "/matches/" + pid, contrib, "contributor")
    act(business, 400, op, "operator", json.dumps({
        "action": "create_assign_task", "projectId": pid, "title": "T", "instructions": "I", "languageCode": "fon",
        "assignedContributorId": contrib, "assignedReviewerId": contrib, "compensationCents": 10,
    }))
    tid = task(business, op, pid, contrib, reviewer, "fon")
    assert get(business, 200, "/workspace", client, "org_client")["workspace"]["projects"][0]["status"] == "IN_EXECUTION"
    assert count(business, "SELECT count(*) FROM compensation_records WHERE task_id=%s AND payment_status='PENDING' AND provider_mode='DISABLED_NO_LIVE_TRANSFER'", tid) == 1
    assert count(business, "SELECT count(*) FROM notifications WHERE user_id=%s AND category='TASK_ASSIGNED'", contrib) == 1
    get(business, 200, "/tasks/" + tid, contrib, "contributor")
    get(business, 200, "/tasks/" + tid, reviewer, "reviewer")
    get(business, 403, "/tasks/" + tid, contrib2, "contributor")
    get(business, 403, "/tasks/" + tid, reviewer2, "reviewer")
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='UNAUTHORIZED_TASK_ACCESS_ATTEMPT' AND target_id=%s", tid) == 2
    act(business, 403, contrib2, "contributor", json.dumps({"action": "submit_work", "taskId": tid, "contentText": "hello world"}))
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='UNAUTHORIZED_TASK_SUBMISSION_ATTEMPT' AND target_id=%s", tid) == 1
    act(business, 400, contrib, "contributor", json.dumps({"action": "submit_work", "taskId": tid, "contentText": "hi"}))
    s1 = act(business, 201, contrib, "contributor", json.dumps({"action": "submit_work", "taskId": tid, "contentText": "Mɛ e ɖo xwé"}))["submission"]["id"]
    def rev(sid, decision, quality):
        return json.dumps({"action": "review_submission", "submissionId": sid, "decision": decision, "qualityScore": quality, "feedback": "Looks good"})
    act(business, 403, contrib, "contributor", rev(s1, "APPROVE", 90))
    act(business, 403, reviewer2, "reviewer", rev(s1, "APPROVE", 90))
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='UNAUTHORIZED_TASK_REVIEW_ATTEMPT' AND target_id=%s", s1) == 1
    act(business, 400, reviewer, "reviewer", rev(s1, "APPROVE", 150))
    act(business, 200, reviewer, "reviewer", rev(s1, "REQUEST_REVISION", 60))
    assert get(business, 200, "/tasks/" + tid, op, "operator")["task"]["status"] == "REVISION_REQUESTED"
    act(business, 409, reviewer, "reviewer", rev(s1, "APPROVE", 95))
    assert act(business, 201, contrib, "contributor", json.dumps({"action": "submit_work", "taskId": tid, "contentText": "Version 2 corrigée"}))["submission"]["revision_number"] == 2
    s2id = get(business, 200, "/tasks/" + tid, contrib, "contributor")["submissions"][0]["id"]
    pid_self = new_project(business, client)
    verify(business, op, op, "fon")
    t_self = task(business, op, pid_self, op, None, "fon")
    s_self = act(business, 201, op, "operator", json.dumps({"action": "submit_work", "taskId": t_self, "contentText": "self made"}))["submission"]["id"]
    denied = act(business, 403, op, "operator", rev(s_self, "APPROVE", 99))
    assert denied["error"]["code"] == "SELF_REVIEW_FORBIDDEN"
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='SELF_REVIEW_BLOCKED' AND target_id=%s AND status='DENIED'", s_self) == 1
    assert count(business, "SELECT count(*) FROM task_reviews WHERE submission_id=%s", s_self) == 0
    act(business, 400, op, "operator", json.dumps({"action": "finalize_delivery", "projectId": pid, "title": "Final", "executiveSummary": "Done"}))
    ok = act(business, 200, reviewer, "reviewer", rev(s2id, "APPROVE", 92))
    assert ok["compensation"]["payment_status"] == "APPROVED"
    assert ok["task"]["status"] == "APPROVED"
    act(business, 409, contrib, "contributor", json.dumps({"action": "submit_work", "taskId": tid, "contentText": "late change"}))
    report = act(business, 201, op, "operator", json.dumps({"action": "finalize_delivery", "projectId": pid, "title": "Final", "executiveSummary": "Done"}))["report"]
    assert float(report["average_quality_score"]) == 92.0
    assert int(report["total_tasks_approved"]) == 1
    assert count(business, "SELECT count(*) FROM compensation_records WHERE task_id=%s AND payment_status='READY_FOR_PAYOUT'", tid) == 1
    assert count(business, "SELECT count(*) FROM business_projects WHERE id=%s AND status='DELIVERED'", pid) == 1
    rid = report["id"]
    get(business, 200, "/reports/" + rid, client, "org_client")
    get(business, 403, "/reports/" + rid, client2, "org_client")
    get(business, 403, "/reports/" + rid, contrib, "contributor")
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='DELIVERY_REPORT_ACCESS_DENIED' AND target_id=%s", rid) == 1
    cid = ok["compensation"]["id"]
    live = act(business, 400, op, "operator", json.dumps({
        "action": "update_compensation", "compensationId": cid, "newStatus": "PAID_SIMULATED", "attemptLiveTransfer": True,
    }))
    assert live["error"]["code"] == "LIVE_TRANSFER_DISABLED"
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='LIVE_MONEY_TRANSFER_BLOCKED' AND target_id=%s", cid) == 1
    paid = act(business, 200, op, "operator", json.dumps({"action": "update_compensation", "compensationId": cid, "newStatus": "PAID_SIMULATED"}))
    assert paid["compensation"]["provider_mode"] == "SANDBOX_SIMULATED"
    act(business, 403, contrib, "contributor", json.dumps({"action": "update_compensation", "compensationId": cid, "newStatus": "PAID_SIMULATED"}))
    act(business, 400, op, "operator", json.dumps({"action": "update_compensation", "compensationId": cid, "newStatus": "WIRED"}))
    wc = get(business, 200, "/workspace", contrib2, "contributor")["workspace"]
    assert wc["tasks"] == []
    assert wc["compensations"] == []
    for t in get(business, 200, "/workspace", reviewer2, "reviewer")["workspace"]["tasks"]:
        assert t["id"] != tid
    assert get(business, 200, "/workspace", client2, "org_client")["workspace"]["deliveryReports"] == []


def test_review_project_operator_only(business, people):
    pid = new_project(business, people["client"])
    act(business, 403, people["client"], "org_client", json.dumps({"action": "review_project", "projectId": pid, "newStatus": "APPROVED_ACTIVE"}))
    act(business, 400, people["op"], "operator", json.dumps({"action": "review_project", "projectId": pid, "newStatus": "WHATEVER"}))
    act(business, 404, people["op"], "operator", json.dumps({"action": "review_project", "projectId": "nope", "newStatus": "UNDER_REVIEW"}))
    r = act(business, 200, people["op"], "operator", json.dumps({"action": "review_project", "projectId": pid, "newStatus": "APPROVED_ACTIVE", "operatorNotes": "ok"}))
    assert r["project"]["status"] == "APPROVED_ACTIVE"
    assert r["project"]["reviewed_by_user_id"] == people["op"]
    assert count(business, "SELECT count(*) FROM notifications WHERE user_id=%s AND category='PROJECT_STATUS'", people["client"]) == 1
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='PROJECT_STATUS_TRANSITIONED' AND target_id=%s", pid) == 1
    act(business, 400, people["op"], "operator", json.dumps({"action": "nope"}))


def test_transaction_rolls_back(business, people):
    pid = new_project(business, people["client"])
    c3 = mk_user(business, "contributor")
    verify(business, people["op"], c3, "fon")
    fid = "fil_" + uuid.uuid4().hex[:8]
    with psycopg.connect(business["url"], autocommit=True) as conn:
        conn.execute(
            "INSERT INTO stored_files (id,owner_user_id,pillar,original_name,storage_key,mime_type,size_bytes,sha256_checksum) VALUES (%s,%s,'school','a.txt',%s,'text/plain',1,'x')",
            (fid, c3, "k/" + fid),
        )
    act(business, 400, people["op"], "operator", json.dumps({
        "action": "create_assign_task", "projectId": pid, "title": "T", "instructions": "I", "languageCode": "fon",
        "assignedContributorId": c3, "sourceFileId": fid, "compensationCents": 5,
    }))
    assert count(business, "SELECT count(*) FROM project_teams WHERE project_id=%s", pid) == 0
    assert count(business, "SELECT count(*) FROM compensation_records WHERE project_id=%s", pid) == 0
    assert count(business, "SELECT count(*) FROM business_projects WHERE id=%s AND status='SUBMITTED'", pid) == 1


def test_business_task_file_acl(business, people):
    pid = new_project(business, people["client"])
    c4 = mk_user(business, "contributor")
    verify(business, people["op"], c4, "fon")
    fid = "fil_" + uuid.uuid4().hex[:8]
    key = "business/" + fid + ".txt"
    path = Path(business["storage"]) / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("source corpus")
    with psycopg.connect(business["url"], autocommit=True) as conn:
        conn.execute(
            "INSERT INTO stored_files (id,owner_user_id,pillar,original_name,storage_key,mime_type,size_bytes,sha256_checksum) VALUES (%s,%s,'business','src.txt',%s,'text/plain',13,'x')",
            (fid, people["op"], key),
        )
    get(business, 403, "/files/" + fid, c4, "contributor")
    created = act(business, 201, people["op"], "operator", json.dumps({
        "action": "create_assign_task", "projectId": pid, "title": "T", "instructions": "I", "languageCode": "fon",
        "assignedContributorId": c4, "assignedReviewerId": people["reviewer"], "sourceFileId": fid, "compensationCents": 5,
    }))
    tid = created["task"]["id"]
    assert count(business, "SELECT count(*) FROM stored_files WHERE id=%s AND task_id=%s AND visibility='assigned_task'", fid, tid) == 1
    f = get(business, 200, "/files/" + fid, c4, "contributor")
    assert f["textContent"] == "source corpus"
    assert "storage_key" not in f["metadata"]
    get(business, 200, "/files/" + fid, people["reviewer"], "reviewer")
    get(business, 200, "/files/" + fid, people["client"], "org_client")
    get(business, 403, "/files/" + fid, people["client2"], "org_client")
    get(business, 403, "/files/" + fid, people["contrib2"], "contributor")
    get(business, 404, "/files/fil_missing", c4, "contributor")
    get(business, 404, "/files/../etc", c4, "contributor")
    assert count(business, "SELECT count(*) FROM audit_events WHERE action='FILE_ACCESS_DENIED' AND target_id=%s", fid) >= 3
    act(business, 409, people["op"], "operator", json.dumps({
        "action": "create_assign_task", "projectId": pid, "title": "T", "instructions": "I", "languageCode": "fon",
        "assignedContributorId": c4, "sourceFileId": fid, "compensationCents": 5,
    }))


def test_pool_stays_bounded(business, people):
    for _ in range(30):
        get(business, 200, "/workspace", people["op"], "operator")
    others = count(
        business,
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = current_user AND pid <> pg_backend_pid()",
    )
    assert others <= 10
