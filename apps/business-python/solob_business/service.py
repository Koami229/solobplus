"""Business actions. Same RBAC, audit, and transaction boundaries as the Java service."""
from __future__ import annotations
import math
import os
from pathlib import Path

from psycopg.types.json import Json

from .db import audit, exec_, notify, one, rows
from .errors import Actor, AppError, Denied
from .ids import new_id
from .matching import score as match_score

OPERATOR_ROLES = {"operator", "admin"}
CREATE_PROJECT_ROLES = {"org_client", "operator", "admin", "project_lead"}
BUSINESS_ROLES = {"org_client", "contributor", "reviewer", "operator", "admin", "project_lead", "commercial", "recruiter"}
MODES = {"MANAGED_PROJECT", "QUALIFIED_TALENT_PROVISION"}
CATEGORIES = {
    "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION", "TRANSLATION_LINGUISTIC_VALIDATION",
    "MULTILINGUAL_DATA_PREP", "AI_EVALUATION_MODEL_TESTING", "EXPERT_DATA_ANNOTATION_QA",
    "SPECIALIZED_AI_PROJECT_TEAM",
}
PROJECT_STATUSES = {"DRAFT", "SUBMITTED", "UNDER_REVIEW", "APPROVED_ACTIVE", "IN_EXECUTION", "QA_REVIEW", "DELIVERED", "CLOSED", "REJECTED"}
PAY_STATUSES = {"PENDING", "APPROVED", "READY_FOR_PAYOUT", "PAID_SIMULATED", "HELD"}
ASSESSMENT_TYPES = {"LANGUAGE_PROFICIENCY", "DOMAIN_SKILL", "ANNOTATION_QA"}
AVAILABILITY = {"AVAILABLE", "PARTIALLY_AVAILABLE", "UNAVAILABLE"}
DECISIONS = {"APPROVE", "REQUEST_REVISION", "REJECT"}
TEXT_MIME = {"text/plain", "text/markdown", "text/csv", "application/json"}
CREATED_ACTIONS = {"create_project", "record_assessment", "create_assign_task", "submit_work", "finalize_delivery"}


def text(body, field) -> str:
    if not isinstance(body, dict):
        return ""
    n = body.get(field)
    if n is None:
        return ""
    if isinstance(n, bool):
        return "true" if n else "false"
    if isinstance(n, (int, float)):
        return str(n)
    if isinstance(n, str):
        return n.strip()
    return ""


def opt(body, field):
    s = text(body, field)
    return s or None


def req(body, field) -> str:
    s = text(body, field)
    if not s:
        raise AppError(400, "VALIDATION_ERROR", f"{field} is required.")
    return s


def num(body, field):
    if not isinstance(body, dict) or field not in body or body[field] is None:
        return None
    n = body[field]
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(float(n)):
        raise AppError(400, "VALIDATION_ERROR", f"{field} must be a number." if not isinstance(n, float) or math.isfinite(n) else f"{field} must be finite.")
    return float(n)


def as_bool(body, field) -> bool:
    if not isinstance(body, dict):
        return False
    n = body.get(field)
    return bool(n) if isinstance(n, bool) else False


def strings(body, field) -> list[str]:
    out = []
    n = body.get(field) if isinstance(body, dict) else None
    if isinstance(n, list):
        for x in n:
            if isinstance(x, str) and x.strip():
                out.append(x.strip())
    if len(out) > 50:
        raise AppError(400, "VALIDATION_ERROR", f"{field} has too many entries.")
    return out


def role(actor: Actor, allowed: set[str]):
    if actor.role not in allowed:
        raise AppError(403, "FORBIDDEN_ROLE", "Your role is not allowed to perform this action.")


def as_list(node) -> list[str]:
    if isinstance(node, list):
        return ["" if x is None else str(x) for x in node]
    return []


def integral(node):
    if isinstance(node, bool) or not isinstance(node, (int, float)):
        return None
    if isinstance(node, float) and (not math.isfinite(node) or node != math.floor(node)):
        return None
    return int(node)


def round_half_away(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def plain_number(value: float) -> str:
    if value == math.floor(value):
        return str(int(value))
    return str(value)


class BusinessService:
    def __init__(self, db, storage_root: Path):
        self.db = db
        self.storage_root = storage_root.resolve()

    def dispatch(self, actor: Actor, body: dict):
        if not isinstance(body, dict):
            raise AppError(400, "VALIDATION_ERROR", "JSON object expected.")
        action = text(body, "action")
        if action == "review_project":
            return wrap("project", self.review_project(actor, body))
        if action == "upsert_talent_profile":
            return wrap("profile", self.upsert_talent_profile(actor, body))
        if action == "record_assessment":
            return wrap("assessment", self.record_assessment(actor, body))
        if action == "create_assign_task":
            return ok(self.create_assign_task(actor, body))
        if action == "submit_work":
            return wrap("submission", self.submit_work(actor, body))
        if action == "review_submission":
            return ok(self.review_submission(actor, body))
        if action == "finalize_delivery":
            return wrap("report", self.finalize_delivery(actor, body))
        if action == "update_compensation":
            return wrap("compensation", self.update_compensation(actor, body))
        raise AppError(400, "UNKNOWN_ACTION", "Unsupported business action.")

    def create_project(self, actor: Actor, body):
        if actor.role not in CREATE_PROJECT_ROLES:
            raise AppError(403, "FORBIDDEN_ROLE", "Role not allowed to create projects.")
        if not isinstance(body, dict):
            raise AppError(400, "VALIDATION_ERROR", "JSON object expected.")
        title = text(body, "title")
        org = text(body, "organizationName")
        if len(title) < 3:
            raise AppError(400, "INVALID_PROJECT_TITLE", "Project title is required (min 3 characters).")
        if not org:
            raise AppError(400, "MISSING_ORGANIZATION", "Organization name is required.")
        if not text(body, "deliverablesSpec") or not text(body, "acceptanceCriteria"):
            raise AppError(400, "MISSING_PROJECT_SPECS", "Deliverables specification and acceptance criteria are required.")
        if text(body, "serviceMode") not in MODES:
            raise AppError(400, "INVALID_SERVICE_MODE", "Invalid service mode.")
        if text(body, "serviceCategory") not in CATEGORIES:
            raise AppError(400, "INVALID_SERVICE_CATEGORY", "Invalid service category.")
        budget = integral(body.get("budgetAmountCents"))
        if budget is None:
            raise AppError(400, "INVALID_BUDGET", "Budget must be an integer number of cents.")
        if budget < 0:
            raise AppError(400, "INVALID_BUDGET", "Project budget cannot be negative.")
        currency = text(body, "currency").upper() if text(body, "currency") else "USD"
        if len(currency) != 3 or not currency.isalpha() or not currency.isupper():
            raise AppError(400, "INVALID_CURRENCY", "Currency must be an ISO-4217 code.")
        estimated = round_half_away(budget * 0.85)
        langs = body["targetLanguages"] if isinstance(body.get("targetLanguages"), list) else []
        dialects = body["targetDialects"] if isinstance(body.get("targetDialects"), list) else []

        def run(c):
            existing = one(c, "SELECT id FROM organizations WHERE owner_user_id=%s AND name=%s FOR UPDATE", actor.id, org)
            if existing:
                org_id = existing["id"]
            else:
                org_id = new_id("org")
                exec_(
                    c,
                    """INSERT INTO organizations (id,owner_user_id,name,country,industry,contact_email,billing_currency,verified)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,FALSE)""",
                    org_id, actor.id, org,
                    text(body, "organizationCountry") or "BJ",
                    text(body, "organizationIndustry") or "AI & Language Technology",
                    actor.email, currency,
                )
            pid = new_id("prj")
            exec_(c, "SELECT set_config('app.org_id', %s, false)", org_id)
            exec_(
                c,
                """INSERT INTO business_projects (id,organization_id,client_user_id,title,service_mode,service_category,status,
                     description,deliverables_spec,acceptance_criteria,target_languages_json,target_dialects_json,
                     amount_minor,estimated_amount_minor,currency,deadline_date)
                   VALUES (%s,%s,%s,%s,%s,%s,'SUBMITTED',%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s)""",
                pid, org_id, actor.id, title, text(body, "serviceMode"), text(body, "serviceCategory"),
                text(body, "description"), text(body, "deliverablesSpec"), text(body, "acceptanceCriteria"),
                Json(langs), Json(dialects), budget, estimated, currency, text(body, "deadlineDate") or None,
            )
            meta = {
                "organizationId": org_id, "serviceMode": text(body, "serviceMode"),
                "serviceCategory": text(body, "serviceCategory"), "budgetAmountCents": budget,
                "targetLanguages": langs,
            }
            audit(c, actor, "PROJECT_REQUEST_CREATED", "PROJECT", pid, "SUCCESS", meta)
            return {"ok": True, "project": {
                "id": pid, "organizationId": org_id, "organizationName": org, "title": title,
                "status": "SUBMITTED", "budgetAmountCents": budget, "estimatedCostCents": estimated, "currency": currency,
            }}
        return self.db.tx(run)

    def review_project(self, actor, body):
        role(actor, OPERATOR_ROLES)
        pid = req(body, "projectId")
        ns = req(body, "newStatus")
        if ns not in PROJECT_STATUSES:
            raise AppError(400, "INVALID_PROJECT_STATUS", "Unknown project status.")
        est = num(body, "estimatedCostCents")
        if est is not None and (est < 0 or est != math.floor(est)):
            raise AppError(400, "INVALID_ESTIMATE", "estimatedCostCents must be a non-negative integer.")

        def run(c):
            p = one(c, "SELECT id, client_user_id, title, status FROM business_projects WHERE id=%s FOR UPDATE", pid)
            if p is None:
                raise AppError(404, "PROJECT_NOT_FOUND", "Business project not found.")
            exec_(
                c,
                """UPDATE business_projects SET status=%s, operator_notes=COALESCE(%s,operator_notes),
                     acceptance_criteria=COALESCE(%s,acceptance_criteria), estimated_amount_minor=COALESCE(%s,estimated_amount_minor),
                     reviewed_by_user_id=%s, updated_at=NOW() WHERE id=%s""",
                ns, opt(body, "operatorNotes"), opt(body, "acceptanceCriteriaOverride"),
                None if est is None else int(est), actor.id, pid,
            )
            notify(c, p["client_user_id"], "PROJECT_STATUS", "Statut du projet mis à jour : " + ns,
                   'Votre projet "' + p["title"] + '" est passé de ' + p["status"] + " à " + ns + ".")
            audit(c, actor, "PROJECT_STATUS_TRANSITIONED", "PROJECT", pid, "SUCCESS",
                  {"previousStatus": p["status"], "newStatus": ns, "operatorNotes": opt(body, "operatorNotes")},
                  before={"status": p["status"]}, after={"status": ns})
            return one(c, "SELECT * FROM business_projects WHERE id=%s", pid)
        return self.db.tx(run)

    def upsert_talent_profile(self, actor, body):
        role(actor, {"contributor", "reviewer", "operator", "admin"})
        target = opt(body, "targetUserId") if opt(body, "targetUserId") and actor.role in OPERATOR_ROLES else actor.id
        headline = req(body, "headline")
        country = req(body, "country")
        hours = num(body, "availabilityHoursPerWeek")
        h = 20 if hours is None else int(hours)
        if h < 0 or h > 168:
            raise AppError(400, "INVALID_AVAILABILITY", "availabilityHoursPerWeek must be between 0 and 168.")
        status = "AVAILABLE" if opt(body, "availabilityStatus") is None else text(body, "availabilityStatus")
        if status not in AVAILABILITY:
            raise AppError(400, "INVALID_AVAILABILITY", "Invalid availability status.")
        cv = as_bool(body, "consentVoiceDataset")
        cc = as_bool(body, "consentLinguisticCorpus")
        langs = strings(body, "nativeLanguages")
        dialects = strings(body, "dialects")
        skills = strings(body, "skills")
        samples = body["workSamples"] if isinstance(body.get("workSamples"), list) else []

        def run(c):
            if one(c, "SELECT id FROM users WHERE id=%s", target) is None:
                raise AppError(404, "USER_NOT_FOUND", "Target user does not exist.")
            from datetime import datetime, timezone
            signed = datetime.now(timezone.utc) if cv or cc else None
            ex = one(c, "SELECT id FROM talent_profiles WHERE user_id=%s FOR UPDATE", target)
            if ex:
                profile_id = ex["id"]
                exec_(
                    c,
                    """UPDATE talent_profiles SET headline=%s, country=%s, native_languages_json=%s::jsonb, dialects_json=%s::jsonb,
                         skills_json=%s::jsonb, work_samples_json=%s::jsonb, availability_hours_per_week=%s, availability_status=%s,
                         consent_voice_dataset=%s, consent_linguistic_corpus=%s, consent_signed_at=COALESCE(%s,consent_signed_at), updated_at=NOW()
                       WHERE user_id=%s""",
                    headline, country, Json(langs), Json(dialects), Json(skills), Json(samples), h, status, cv, cc, signed, target,
                )
            else:
                profile_id = new_id("tal")
                exec_(
                    c,
                    """INSERT INTO talent_profiles (id,user_id,headline,country,native_languages_json,dialects_json,skills_json,work_samples_json,
                         availability_hours_per_week,availability_status,consent_voice_dataset,consent_linguistic_corpus,consent_signed_at)
                       VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)""",
                    profile_id, target, headline, country, Json(langs), Json(dialects), Json(skills), Json(samples), h, status, cv, cc, signed,
                )
            audit(c, actor, "TALENT_PROFILE_SAVED", "TALENT_PROFILE", profile_id, "SUCCESS", {
                "targetUserId": target,
                "note": "Claimed languages remain UNVERIFIED until a corresponding assessment is passed.",
                "claimedLanguages": langs,
            })
            return talent(c, target)
        return self.db.tx(run)

    def record_assessment(self, actor, body):
        role(actor, OPERATOR_ROLES)
        talent_id = req(body, "talentUserId")
        kind = req(body, "assessmentType")
        skill = req(body, "skillName")
        if kind not in ASSESSMENT_TYPES:
            raise AppError(400, "INVALID_ASSESSMENT_TYPE", "Invalid assessment type.")
        score = num(body, "score")
        passing = num(body, "passingScore")
        if score is None or score < 0 or score > 100:
            raise AppError(400, "INVALID_SCORE", "Assessment score must be between 0 and 100.")
        ps = 75.0 if passing is None else passing
        if ps < 0 or ps > 100:
            raise AppError(400, "INVALID_SCORE", "Passing score must be between 0 and 100.")
        lang = None if opt(body, "languageCode") is None else text(body, "languageCode").lower()
        if kind == "LANGUAGE_PROFICIENCY" and lang is None:
            raise AppError(400, "MISSING_LANGUAGE", "languageCode is required for a language assessment.")
        passed = score >= ps

        def run(c):
            if one(c, "SELECT id FROM users WHERE id=%s", talent_id) is None:
                raise AppError(404, "USER_NOT_FOUND", "Talent user does not exist.")
            aid = new_id("asr")
            exec_(
                c,
                """INSERT INTO talent_assessments (id,talent_user_id,assessment_type,language_code,dialect,skill_name,score,passing_score,passed,verified_by_user_id,notes)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                aid, talent_id, kind, lang, opt(body, "dialect"), skill, score, ps, passed, actor.id, opt(body, "notes"),
            )
            audit(c, actor, "TALENT_ASSESSMENT_RECORDED", "TALENT_ASSESSMENT", aid, "SUCCESS", {
                "talentUserId": talent_id, "assessmentType": kind, "languageCode": lang,
                "score": score, "passingScore": ps, "passed": passed,
            })
            return one(c, "SELECT * FROM talent_assessments WHERE id=%s", aid)
        return self.db.tx(run)

    def matches(self, actor, project_id):
        role(actor, OPERATOR_ROLES)

        def run(c):
            p = one(c, "SELECT * FROM business_projects WHERE id=%s", project_id)
            if p is None:
                raise AppError(404, "PROJECT_NOT_FOUND", "Project not found.")
            tl = as_list(p["target_languages_json"])
            td = as_list(p["target_dialects_json"])
            cands = []
            for r in rows(c, "SELECT user_id FROM talent_profiles"):
                d = talent(c, r["user_id"])
                if d["profile"] is None or d["user"] is None:
                    continue
                pr = d["profile"]
                vs = d["verificationSummary"]
                res = match_score(tl, td, {
                    "verified_languages": as_list(vs["verifiedLanguages"]),
                    "claimed_languages": as_list(pr["native_languages_json"]),
                    "dialects": as_list(pr["dialects_json"]),
                    "passed_domain_skills": as_list(vs["passedDomainSkills"]),
                    "availability_status": pr["availability_status"],
                    "hours_per_week": int(pr["availability_hours_per_week"]),
                })
                u = d["user"]
                cands.append({
                    "userId": u["id"], "fullName": u["full_name"], "email": u["email"], "role": u["role"],
                    "headline": pr["headline"], "country": pr["country"], "matchScore": res["score"],
                    "eligibleForVerifiedAssignment": res["eligible"],
                    "verifiedLanguages": vs["verifiedLanguages"],
                    "unverifiedClaimedLanguages": vs["unverifiedClaimedLanguages"],
                    "passedDomainSkills": vs["passedDomainSkills"],
                    "explanationReasons": res["reasons"],
                })
            cands.sort(key=lambda item: item["matchScore"], reverse=True)
            return {
                "ok": True, "projectId": project_id, "projectTitle": p["title"],
                "targetLanguages": [s.lower() for s in tl], "candidates": cands,
            }
        return self.db.tx(run)

    def create_assign_task(self, actor, body):
        role(actor, OPERATOR_ROLES)
        pid = req(body, "projectId")
        title = req(body, "title")
        instr = req(body, "instructions")
        contributor = req(body, "assignedContributorId")
        lang = req(body, "languageCode").lower()
        reviewer = opt(body, "assignedReviewerId")
        src = opt(body, "sourceFileId")
        comp = num(body, "compensationCents")
        if comp is None or comp < 0 or comp != math.floor(comp):
            raise AppError(400, "INVALID_COMPENSATION", "compensationCents must be a non-negative integer.")
        currency = "USD" if opt(body, "currency") is None else text(body, "currency").upper()
        if len(currency) != 3 or not currency.isalpha() or not currency.isupper():
            raise AppError(400, "INVALID_CURRENCY", "Currency must be an ISO-4217 code.")
        if contributor == reviewer:
            raise AppError(400, "REVIEWER_IS_CONTRIBUTOR", "The assigned reviewer cannot be the contributor of the same task.")
        flag = body.get("requireVerifiedLanguage") if isinstance(body, dict) else None
        require_verified = not (isinstance(flag, bool) and flag is False)

        def run(c):
            p = one(c, "SELECT id, title, status FROM business_projects WHERE id=%s FOR UPDATE", pid)
            if p is None:
                raise AppError(404, "PROJECT_NOT_FOUND", "Project not found.")
            person = talent(c, contributor)
            if person["user"] is None:
                raise AppError(404, "CONTRIBUTOR_NOT_FOUND", "Assigned contributor user does not exist.")
            if reviewer is not None:
                r = one(c, "SELECT role FROM users WHERE id=%s", reviewer)
                if r is None:
                    raise AppError(404, "REVIEWER_NOT_FOUND", "Assigned reviewer does not exist.")
                if r["role"] not in {"reviewer", "operator", "admin"}:
                    raise AppError(400, "INVALID_REVIEWER_ROLE", "Assigned reviewer must have a reviewer, operator or admin role.")
            verified = as_list(person["verificationSummary"]["verifiedLanguages"])
            if require_verified and lang not in verified:
                raise Denied(
                    400, "UNVERIFIED_LANGUAGE_PROFICIENCY",
                    "Contributor '" + person["user"]["full_name"] + "' has NOT passed a verified proficiency assessment for language '" + lang
                    + "'. SOLOB+ forbids assigning contributors to language-specific tasks without a passed assessment.",
                    actor, "TASK_ASSIGNMENT_BLOCKED_UNVERIFIED_LANGUAGE", "PROJECT", pid,
                    {"contributorUserId": contributor, "requiredLanguage": lang,
                     "verifiedLanguages": person["verificationSummary"]["verifiedLanguages"],
                     "unverifiedClaimedLanguages": person["verificationSummary"]["unverifiedClaimedLanguages"]},
                )
            if src is not None:
                f = one(c, "SELECT pillar, task_id FROM stored_files WHERE id=%s FOR UPDATE", src)
                if f is None:
                    raise AppError(404, "FILE_NOT_FOUND", "Source file not found.")
                if f["pillar"] != "business":
                    raise AppError(400, "INVALID_SOURCE_FILE", "Only Business files can be attached to a Business task.")
                if f["task_id"] is not None:
                    raise AppError(409, "SOURCE_FILE_ALREADY_BOUND", "This file is already bound to another task.")
            team = one(c, "SELECT id FROM project_teams WHERE project_id=%s ORDER BY created_at LIMIT 1", pid)
            if team:
                team_id = team["id"]
            else:
                team_id = new_id("tem")
                exec_(c, "INSERT INTO project_teams (id,project_id,name,lead_operator_id) VALUES (%s,%s,%s,%s)",
                      team_id, pid, "Équipe " + p["title"], actor.id)
            expl = {"verifiedLanguage": lang, "verifiedLanguagesList": person["verificationSummary"]["verifiedLanguages"]}
            exec_(
                c,
                """INSERT INTO project_team_members (id,team_id,project_id,user_id,member_role,match_score,match_explanation_json,assigned_by_user_id)
                   VALUES (%s,%s,%s,%s,'CONTRIBUTOR',92.0,%s::jsonb,%s) ON CONFLICT (project_id,user_id,member_role) DO NOTHING""",
                new_id("ptm"), team_id, pid, contributor, Json(expl), actor.id,
            )
            task_id = new_id("tsk")
            exec_(
                c,
                """INSERT INTO business_tasks (id,project_id,assigned_contributor_id,assigned_reviewer_id,title,instructions,language_code,dialect,source_file_id,
                     status,amount_minor,currency,due_date,created_by_user_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'ASSIGNED',%s,%s,%s,%s)""",
                task_id, pid, contributor, reviewer, title, instr, lang, opt(body, "dialect"), src,
                int(comp), currency, opt(body, "dueDate"), actor.id,
            )
            if src is not None:
                exec_(c, "UPDATE stored_files SET visibility='assigned_task', project_id=%s, task_id=%s WHERE id=%s", pid, task_id, src)
            comp_id = new_id("cmp")
            exec_(
                c,
                """INSERT INTO compensation_records (id,project_id,task_id,contributor_user_id,amount_minor,currency,payment_status,provider_mode,audit_note)
                   VALUES (%s,%s,%s,%s,%s,%s,'PENDING','DISABLED_NO_LIVE_TRANSFER',%s)""",
                comp_id, pid, task_id, contributor, int(comp), currency,
                "Task assigned; compensation escrowed in PENDING status (no live money transfer configured).",
            )
            exec_(c, "UPDATE business_projects SET status='IN_EXECUTION', updated_at=NOW() WHERE id=%s AND status IN ('SUBMITTED','UNDER_REVIEW','APPROVED_ACTIVE')", pid)
            notify(c, contributor, "TASK_ASSIGNED", "Nouvelle tâche assignée : " + title,
                   "Une tâche vérifiée (" + lang.upper() + ") vous a été attribuée.")
            audit(c, actor, "TASK_CREATED_AND_ASSIGNED", "TASK", task_id, "SUCCESS", {
                "projectId": pid, "assignedContributorId": contributor, "assignedReviewerId": reviewer,
                "languageCode": lang, "compensationCents": int(comp),
            })
            return {"task": one(c, "SELECT * FROM business_tasks WHERE id=%s", task_id),
                    "compensation": one(c, "SELECT * FROM compensation_records WHERE id=%s", comp_id)}
        return self.db.tx(run)

    def task(self, actor, task_id):
        def run(c):
            t = one(c, "SELECT * FROM business_tasks WHERE id=%s", task_id)
            if t is None:
                raise AppError(404, "TASK_NOT_FOUND", "Task not found.")
            if not can_see_task(actor, t):
                raise Denied(
                    403, "FORBIDDEN_TASK_ACCESS",
                    "You are not authorized to view or access this task. Contributors may only access tasks explicitly assigned to them.",
                    actor, "UNAUTHORIZED_TASK_ACCESS_ATTEMPT", "TASK", task_id,
                    {"assignedContributorId": t.get("assigned_contributor_id"), "requestingUserId": actor.id},
                )
            return {"ok": True, "task": t,
                    "submissions": rows(c, "SELECT * FROM task_submissions WHERE task_id=%s ORDER BY revision_number DESC", task_id),
                    "reviews": rows(c, "SELECT * FROM task_reviews WHERE task_id=%s ORDER BY reviewed_at DESC", task_id)}
        return self.db.tx(run)

    def submit_work(self, actor, body):
        role(actor, {"contributor", "operator", "admin"})
        task_id = req(body, "taskId")
        content = text(body, "contentText")
        att = opt(body, "attachmentFileId")
        if len(content) > 200_000:
            raise AppError(400, "INVALID_SUBMISSION_CONTENT", "Submission content is too long.")
        payload = body["structuredPayload"] if isinstance(body.get("structuredPayload"), dict) else {}

        def run(c):
            t = one(c, "SELECT * FROM business_tasks WHERE id=%s FOR UPDATE", task_id)
            if t is None:
                raise AppError(404, "TASK_NOT_FOUND", "Task not found.")
            assignee = t.get("assigned_contributor_id")
            if actor.role == "contributor" and actor.id != assignee:
                raise Denied(403, "FORBIDDEN_TASK_SUBMISSION", "You cannot submit work for a task not assigned to you.",
                             actor, "UNAUTHORIZED_TASK_SUBMISSION_ATTEMPT", "TASK", task_id, {"assignedContributorId": assignee})
            if len(content) < 5:
                raise AppError(400, "INVALID_SUBMISSION_CONTENT", "Submission content is required (min 5 characters).")
            st = t["status"]
            if st in {"APPROVED", "REJECTED"}:
                raise AppError(409, "TASK_CLOSED", "This task is closed (" + st + "); no new revision can be submitted.")
            if att is not None:
                f = one(c, "SELECT owner_user_id, pillar, task_id FROM stored_files WHERE id=%s FOR UPDATE", att)
                if f is None:
                    raise AppError(404, "FILE_NOT_FOUND", "Attachment not found.")
                if f["owner_user_id"] != actor.id or f["pillar"] != "business" or (f["task_id"] is not None and f["task_id"] != task_id):
                    raise AppError(403, "FORBIDDEN_ATTACHMENT", "You can only attach your own Business files.")
                exec_(c, "UPDATE stored_files SET visibility='assigned_task', project_id=%s, task_id=%s WHERE id=%s", t["project_id"], task_id, att)
            rev = one(c, "SELECT COALESCE(MAX(revision_number),0)+1 AS n FROM task_submissions WHERE task_id=%s", task_id)["n"]
            sid = new_id("tsb")
            dialect = opt(body, "dialect") if opt(body, "dialect") is not None else t.get("dialect")
            exec_(
                c,
                """INSERT INTO task_submissions (id,task_id,project_id,contributor_user_id,revision_number,content_text,structured_payload_json,language_code,dialect,attachment_file_id,contributor_notes)
                   VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)""",
                sid, task_id, t["project_id"], actor.id, rev, content, Json(payload), t["language_code"], dialect, att, opt(body, "contributorNotes"),
            )
            exec_(c, "UPDATE business_tasks SET status='SUBMITTED', updated_at=NOW() WHERE id=%s", task_id)
            audit(c, actor, "TASK_WORK_SUBMITTED", "TASK_SUBMISSION", sid, "SUCCESS", {
                "taskId": task_id, "projectId": t["project_id"], "revisionNumber": rev, "languageCode": t["language_code"],
            })
            return one(c, "SELECT * FROM task_submissions WHERE id=%s", sid)
        return self.db.tx(run)

    def review_submission(self, actor, body):
        role(actor, {"reviewer", "operator", "admin"})
        sid = req(body, "submissionId")
        decision = req(body, "decision")
        feedback = text(body, "feedback")
        if decision not in DECISIONS:
            raise AppError(400, "INVALID_DECISION", "Invalid review decision.")
        q = num(body, "qualityScore")
        acc = num(body, "accuracyScore")
        fid = num(body, "linguisticFidelityScore")
        for d in (q, acc, fid):
            if d is not None and (d < 0 or d > 100):
                raise AppError(400, "INVALID_QUALITY_SCORE", "Quality score must be between 0 and 100.")
        if q is None:
            raise AppError(400, "INVALID_QUALITY_SCORE", "Quality score must be between 0 and 100.")
        if len(feedback) < 3:
            raise AppError(400, "MISSING_REVIEW_FEEDBACK", "Reviewer feedback is required.")

        def run(c):
            s = one(c, "SELECT * FROM task_submissions WHERE id=%s", sid)
            if s is None:
                raise AppError(404, "SUBMISSION_NOT_FOUND", "Task submission not found.")
            task_id = s["task_id"]
            t = one(c, "SELECT * FROM business_tasks WHERE id=%s FOR UPDATE", task_id)
            if actor.id == s["contributor_user_id"] or actor.id == t.get("assigned_contributor_id"):
                raise Denied(403, "SELF_REVIEW_FORBIDDEN", "You cannot review your own deliverable.",
                             actor, "SELF_REVIEW_BLOCKED", "TASK_SUBMISSION", sid, {"taskId": task_id})
            if actor.role == "reviewer" and not can_see_task(actor, t):
                raise Denied(403, "FORBIDDEN_TASK_REVIEW", "You are not the reviewer assigned to this task.",
                             actor, "UNAUTHORIZED_TASK_REVIEW_ATTEMPT", "TASK_SUBMISSION", sid,
                             {"taskId": task_id, "assignedReviewerId": t.get("assigned_reviewer_id")})
            latest = one(c, "SELECT id FROM task_submissions WHERE task_id=%s ORDER BY revision_number DESC LIMIT 1", task_id)
            if t["status"] != "SUBMITTED" or sid != latest["id"]:
                raise AppError(409, "SUBMISSION_NOT_REVIEWABLE", "Only the latest revision of a task awaiting review can be reviewed.")
            rid = new_id("rev")
            exec_(
                c,
                """INSERT INTO task_reviews (id,submission_id,task_id,reviewer_user_id,decision,quality_score,accuracy_score,linguistic_fidelity_score,disagreement_flag,disagreement_resolution_notes,feedback)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                rid, sid, task_id, actor.id, decision, q, q if acc is None else acc, q if fid is None else fid,
                as_bool(body, "disagreementFlag"), opt(body, "disagreementResolutionNotes"), feedback,
            )
            ns = {"APPROVE": "APPROVED", "REQUEST_REVISION": "REVISION_REQUESTED"}.get(decision, "REJECTED")
            exec_(c, "UPDATE business_tasks SET status=%s, updated_at=NOW() WHERE id=%s", ns, task_id)
            qs = plain_number(q)
            if decision == "APPROVE":
                exec_(c, "UPDATE compensation_records SET payment_status='APPROVED', approved_by_user_id=%s, audit_note=%s, updated_at=NOW() WHERE task_id=%s",
                      actor.id, "Approved after QA review (" + rid + ") with quality score " + qs + "/100.", task_id)
            elif decision == "REJECT":
                exec_(c, "UPDATE compensation_records SET payment_status='HELD', audit_note=%s, updated_at=NOW() WHERE task_id=%s",
                      "Held due to submission rejection (" + rid + ").", task_id)
            notify(c, s["contributor_user_id"], "TASK_REVIEWED", "Révision QA terminée : " + decision,
                   "Votre soumission (rév. #" + str(int(s["revision_number"])) + ") a reçu la décision " + decision + " (Score qualité : " + qs + "/100).")
            audit(c, actor, "TASK_SUBMISSION_REVIEWED", "TASK_REVIEW", rid, "SUCCESS", {
                "submissionId": sid, "taskId": task_id, "decision": decision, "qualityScore": q, "newTaskStatus": ns,
            })
            comp = one(c, "SELECT * FROM compensation_records WHERE task_id=%s", task_id)
            return {"review": one(c, "SELECT * FROM task_reviews WHERE id=%s", rid),
                    "task": one(c, "SELECT * FROM business_tasks WHERE id=%s", task_id),
                    "compensation": comp}
        return self.db.tx(run)

    def finalize_delivery(self, actor, body):
        role(actor, OPERATOR_ROLES)
        pid = req(body, "projectId")
        title = req(body, "title")
        summary = req(body, "executiveSummary")

        def run(c):
            p = one(c, "SELECT * FROM business_projects WHERE id=%s FOR UPDATE", pid)
            if p is None:
                raise AppError(404, "PROJECT_NOT_FOUND", "Project not found.")
            tasks = rows(c, "SELECT id, title, language_code, dialect, assigned_contributor_id FROM business_tasks WHERE project_id=%s AND status='APPROVED'", pid)
            if not tasks:
                raise AppError(400, "NO_APPROVED_TASKS", "Cannot finalize project delivery before at least one task is QA-approved.")
            avg = one(c, """SELECT COUNT(*) AS n, ROUND(AVG(r.quality_score),2) AS q, ROUND(AVG(r.linguistic_fidelity_score),2) AS f
                            FROM task_reviews r JOIN business_tasks t ON t.id=r.task_id WHERE t.project_id=%s AND r.decision='APPROVE'""", pid)
            any_review = int(avg["n"]) > 0
            aq = float(avg["q"]) if any_review else 90.0
            af = float(avg["f"]) if any_review else 90.0
            deliverables = []
            for t in tasks:
                ls = one(c, "SELECT id, revision_number, content_text, language_code, dialect, submitted_at FROM task_submissions WHERE task_id=%s ORDER BY revision_number DESC LIMIT 1", t["id"])
                deliverables.append({
                    "taskId": t["id"], "taskTitle": t["title"], "languageCode": t["language_code"],
                    "dialect": t["dialect"], "latestSubmission": ls,
                })
            rid = new_id("dlv")
            metrics = {"averageQualityScore": aq, "averageLinguisticFidelityScore": af, "approvedTasksCount": len(tasks), "qaVerified": True}
            exec_(
                c,
                """INSERT INTO delivery_reports (id,project_id,prepared_by_user_id,title,executive_summary,deliverables_summary_json,quality_metrics_json,total_tasks_approved,average_quality_score,client_authorized)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,TRUE)""",
                rid, pid, actor.id, title, summary, Json(deliverables), Json(metrics), len(tasks), aq,
            )
            exec_(c, "UPDATE business_projects SET status='DELIVERED', updated_at=NOW() WHERE id=%s", pid)
            exec_(
                c,
                """UPDATE compensation_records SET payment_status='READY_FOR_PAYOUT',
                     audit_note=COALESCE(audit_note,'') || ' | Project delivered (' || %s || '); ready for payout once payment provider is enabled.', updated_at=NOW()
                   WHERE project_id=%s AND payment_status='APPROVED'""",
                rid, pid,
            )
            notify(c, p["client_user_id"], "PROJECT_DELIVERED", "Livrable final disponible : " + title,
                   'Le rapport de livraison officiel pour "' + p["title"] + '" est prêt pour consultation.')
            audit(c, actor, "PROJECT_DELIVERABLES_FINALIZED", "DELIVERY_REPORT", rid, "SUCCESS",
                  {"projectId": pid, "totalTasksApproved": len(tasks), "averageQualityScore": aq})
            return one(c, "SELECT * FROM delivery_reports WHERE id=%s", rid)
        return self.db.tx(run)

    def report(self, actor, report_id):
        role(actor, {"org_client", "operator", "admin"})

        def run(c):
            # The denial audit has to see the row. Organisation clients are still refused below.
            exec_(c, "SELECT set_config('app.staff', '1', false)")
            r = one(c, """SELECT dr.*, p.client_user_id, p.title AS project_title, p.service_mode
                          FROM delivery_reports dr JOIN business_projects p ON p.id=dr.project_id WHERE dr.id=%s""", report_id)
            if r is None:
                raise AppError(404, "DELIVERY_REPORT_NOT_FOUND", "Delivery report not found.")
            if actor.role == "org_client" and actor.id != r["client_user_id"]:
                raise Denied(403, "FORBIDDEN_DELIVERY_REPORT", "You are not authorized to view another organization’s delivery report.",
                             actor, "DELIVERY_REPORT_ACCESS_DENIED", "DELIVERY_REPORT", report_id,
                             {"reportProjectClientId": r["client_user_id"], "requestingUserId": actor.id})
            return wrap("report", r)
        return self.db.tx(run)

    def update_compensation(self, actor, body):
        role(actor, OPERATOR_ROLES)
        cid = req(body, "compensationId")
        ns = req(body, "newStatus")
        if as_bool(body, "attemptLiveTransfer"):
            provider = os.environ.get("PAYMENT_PROVIDER", "disabled")

            def blocked(c):
                raise Denied(400, "LIVE_TRANSFER_DISABLED",
                             "Live real-money transfers are disabled until a payment provider is configured, legally verified, and tested in sandbox.",
                             actor, "LIVE_MONEY_TRANSFER_BLOCKED", "COMPENSATION", cid,
                             {"reason": "PAYMENT_PROVIDER_DISABLED_BY_POLICY", "paymentProvider": provider})
            return self.db.tx(blocked)
        if ns not in PAY_STATUSES:
            raise AppError(400, "INVALID_PAYMENT_STATUS", "Invalid payment status.")

        def run(c):
            cur = one(c, "SELECT * FROM compensation_records WHERE id=%s FOR UPDATE", cid)
            if cur is None:
                raise AppError(404, "COMPENSATION_NOT_FOUND", "Compensation record not found.")
            mode = "SANDBOX_SIMULATED" if ns == "PAID_SIMULATED" else "DISABLED_NO_LIVE_TRANSFER"
            prev = cur["payment_status"]
            note = opt(body, "auditNote") or ("Status updated from " + prev + " to " + ns + " (Simulated/Audited).")
            exec_(c, "UPDATE compensation_records SET payment_status=%s, provider_mode=%s, approved_by_user_id=%s, audit_note=COALESCE(%s,audit_note), updated_at=NOW() WHERE id=%s",
                  ns, mode, actor.id, note, cid)
            audit(c, actor, "COMPENSATION_STATUS_UPDATED", "COMPENSATION", cid, "SUCCESS", {
                "previousStatus": prev, "newStatus": ns, "providerMode": mode, "amountCents": cur["amount_minor"],
            }, before={"paymentStatus": prev, "amountMinor": cur["amount_minor"]},
               after={"paymentStatus": ns, "amountMinor": cur["amount_minor"]})
            return one(c, "SELECT * FROM compensation_records WHERE id=%s", cid)
        return self.db.tx(run)

    def workspace(self, actor):
        def run(c):
            r = actor.role
            op = r in OPERATOR_ROLES or r == "project_lead"
            if op:
                projects = rows(c, "SELECT p.*, o.name AS organization_name FROM business_projects p JOIN organizations o ON o.id=p.organization_id ORDER BY p.created_at DESC")
            elif r == "org_client":
                projects = rows(c, "SELECT p.*, o.name AS organization_name FROM business_projects p JOIN organizations o ON o.id=p.organization_id WHERE p.client_user_id=%s ORDER BY p.created_at DESC", actor.id)
            else:
                projects = rows(c, """SELECT DISTINCT p.id, p.title, p.service_mode, p.service_category, p.status, p.target_languages_json, p.deadline_date, o.name AS organization_name
                    FROM business_projects p JOIN organizations o ON o.id=p.organization_id JOIN business_tasks t ON t.project_id=p.id
                    WHERE t.assigned_contributor_id=%s OR t.assigned_reviewer_id=%s""", actor.id, actor.id)
            if op:
                tasks = rows(c, "SELECT t.*, p.title AS project_title, u.full_name AS contributor_name FROM business_tasks t JOIN business_projects p ON p.id=t.project_id LEFT JOIN users u ON u.id=t.assigned_contributor_id ORDER BY t.created_at DESC")
            elif r == "reviewer":
                tasks = rows(c, "SELECT t.*, p.title AS project_title, u.full_name AS contributor_name FROM business_tasks t JOIN business_projects p ON p.id=t.project_id LEFT JOIN users u ON u.id=t.assigned_contributor_id WHERE (t.assigned_reviewer_id=%s OR t.assigned_reviewer_id IS NULL) AND t.assigned_contributor_id IS DISTINCT FROM %s ORDER BY t.created_at DESC", actor.id, actor.id)
            elif r == "contributor":
                tasks = rows(c, "SELECT t.*, p.title AS project_title FROM business_tasks t JOIN business_projects p ON p.id=t.project_id WHERE t.assigned_contributor_id=%s ORDER BY t.created_at DESC", actor.id)
            else:
                tasks = rows(c, "SELECT t.id, t.project_id, t.title, t.language_code, t.dialect, t.status, t.due_date, p.title AS project_title FROM business_tasks t JOIN business_projects p ON p.id=t.project_id WHERE p.client_user_id=%s ORDER BY t.created_at DESC", actor.id)
            if op:
                submissions = rows(c, "SELECT s.*, t.title AS task_title, u.full_name AS contributor_name FROM task_submissions s JOIN business_tasks t ON t.id=s.task_id JOIN users u ON u.id=s.contributor_user_id ORDER BY s.submitted_at DESC")
            elif r == "reviewer":
                submissions = rows(c, "SELECT s.*, t.title AS task_title, u.full_name AS contributor_name FROM task_submissions s JOIN business_tasks t ON t.id=s.task_id JOIN users u ON u.id=s.contributor_user_id WHERE (t.assigned_reviewer_id=%s OR t.assigned_reviewer_id IS NULL) AND s.contributor_user_id<>%s ORDER BY s.submitted_at DESC", actor.id, actor.id)
            elif r == "contributor":
                submissions = rows(c, "SELECT s.*, t.title AS task_title FROM task_submissions s JOIN business_tasks t ON t.id=s.task_id WHERE s.contributor_user_id=%s ORDER BY s.submitted_at DESC", actor.id)
            else:
                submissions = []
            if op:
                reports = rows(c, "SELECT dr.*, p.title AS project_title FROM delivery_reports dr JOIN business_projects p ON p.id=dr.project_id ORDER BY dr.finalized_at DESC")
            elif r == "org_client":
                reports = rows(c, "SELECT dr.*, p.title AS project_title FROM delivery_reports dr JOIN business_projects p ON p.id=dr.project_id WHERE p.client_user_id=%s ORDER BY dr.finalized_at DESC", actor.id)
            else:
                reports = []
            if op:
                comps = rows(c, "SELECT c.*, t.title AS task_title, p.title AS project_title, u.full_name AS contributor_name FROM compensation_records c JOIN business_tasks t ON t.id=c.task_id JOIN business_projects p ON p.id=c.project_id JOIN users u ON u.id=c.contributor_user_id ORDER BY c.created_at DESC")
            elif r == "contributor":
                comps = rows(c, "SELECT c.*, t.title AS task_title, p.title AS project_title FROM compensation_records c JOIN business_tasks t ON t.id=c.task_id JOIN business_projects p ON p.id=c.project_id WHERE c.contributor_user_id=%s ORDER BY c.created_at DESC", actor.id)
            else:
                comps = []
            directory = []
            if op:
                for u in rows(c, "SELECT id FROM users WHERE role IN ('contributor','reviewer') ORDER BY created_at ASC"):
                    directory.append(talent(c, u["id"]))
            elif r in {"contributor", "reviewer"}:
                directory.append(talent(c, actor.id))
            return wrap("workspace", {
                "projects": projects, "tasks": tasks, "submissions": submissions,
                "deliveryReports": reports, "compensations": comps, "talentDirectory": directory,
            })
        return self.db.tx(run)

    def file(self, actor, file_id):
        def run(c):
            f = one(c, "SELECT * FROM stored_files WHERE id=%s", file_id)
            if f is None:
                raise AppError(404, "FILE_NOT_FOUND", "File not found.")
            ok_access = f["owner_user_id"] == actor.id or actor.role == "admin"
            if not ok_access and f["pillar"] == "business":
                if actor.role == "operator":
                    ok_access = True
                elif f["task_id"] is not None:
                    t = one(c, "SELECT t.assigned_contributor_id, t.assigned_reviewer_id, p.client_user_id FROM business_tasks t JOIN business_projects p ON p.id=t.project_id WHERE t.id=%s", f["task_id"])
                    if t is not None:
                        for k in ("assigned_contributor_id", "assigned_reviewer_id", "client_user_id"):
                            if actor.id == t.get(k):
                                ok_access = True
            if not ok_access:
                raise Denied(403, "FORBIDDEN_FILE_ACCESS", "You do not have access to this file.",
                             actor, "FILE_ACCESS_DENIED", "FILE", file_id, {"pillar": f["pillar"]})
            return f
        meta = self.db.tx(run)
        path = (self.storage_root / meta["storage_key"]).resolve()
        root = self.storage_root
        if root not in path.parents:
            raise AppError(400, "INVALID_STORAGE_KEY", "Invalid storage key.")
        try:
            data = path.read_bytes()
        except OSError:
            raise AppError(404, "FILE_CONTENT_MISSING", "File content is missing from storage.")
        meta.pop("storage_key", None)
        out = {"ok": True, "metadata": meta}
        if meta.get("mime_type") in TEXT_MIME:
            out["textContent"] = data.decode("utf-8", "replace")
        else:
            out["textContent"] = None
        return out


def talent(c, uid):
    profile = one(c, "SELECT * FROM talent_profiles WHERE user_id=%s", uid)
    user = one(c, "SELECT id, full_name, email, role FROM users WHERE id=%s", uid)
    assessments = rows(c, "SELECT * FROM talent_assessments WHERE talent_user_id=%s ORDER BY evaluated_at DESC", uid)
    verified = []
    domain = []
    for x in assessments:
        if not x["passed"]:
            continue
        if x["assessment_type"] == "LANGUAGE_PROFICIENCY":
            if x["language_code"] is not None:
                lang = str(x["language_code"]).lower()
                if lang not in verified:
                    verified.append(lang)
        else:
            domain.append(x["skill_name"])
    unverified = []
    if profile is not None:
        for lang in as_list(profile["native_languages_json"]):
            ll = lang.lower()
            if ll not in verified:
                unverified.append(ll)
    return {
        "user": user, "profile": profile, "assessments": assessments,
        "verificationSummary": {
            "verifiedLanguages": verified, "unverifiedClaimedLanguages": unverified,
            "passedDomainSkills": domain, "hasVerifiedLanguageSkills": bool(verified),
        },
    }


def can_see_task(actor: Actor, t) -> bool:
    contributor = t.get("assigned_contributor_id")
    reviewer = t.get("assigned_reviewer_id")
    return (actor.role in OPERATOR_ROLES
            or (actor.role == "contributor" and actor.id == contributor)
            or (actor.role == "reviewer" and (actor.id == reviewer or reviewer is None)))


def wrap(key, value):
    return {"ok": True, key: value}


def ok(value):
    out = {"ok": True}
    out.update(value)
    return out
