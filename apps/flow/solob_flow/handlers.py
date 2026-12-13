"""Side effects for the staffing flow. Callers own the transaction."""
from __future__ import annotations
import json
import logging
import secrets

from psycopg.types.json import Json

from .definition import MAX_LANGUAGE_ATTEMPTS, questions_for
from .engine import Instance
from .errors import FlowError
from .grading import PASSING_PERCENT, grade
from .language import parse_language

AVAILABILITY = {
    "partiel": "PARTIALLY_AVAILABLE",
    "plein": "AVAILABLE",
    "equipe": "AVAILABLE",
    "rotation": "PARTIALLY_AVAILABLE",
}


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def run(conn, name: str, inst: Instance) -> dict:
    from .observe import REQUEST_ID
    logging.getLogger("solob_flow").info(json.dumps({
        "service": "solob-flow",
        "event": "step",
        "request_id": REQUEST_ID.get(),
        "run_id": inst.id,
        "step": inst.current_step,
        "handler": name,
    }, ensure_ascii=True))
    from . import finance as fin
    from . import operations as ops
    fn = {
        "intake": intake,
        "draft_offer": draft_offer,
        "screen_candidate": screen_candidate,
        "assign_language_test": assign_language_test,
        "score_language_test": score_language_test,
        "open_onboarding": open_onboarding,
        "assign_mission": assign_mission,
        "notify_rejection": notify_rejection,
        "sales_intake": __import__("solob_flow.sales", fromlist=["sales_intake"]).sales_intake,
        "sales_qualify": __import__("solob_flow.sales", fromlist=["sales_qualify"]).sales_qualify,
        "sales_draft": __import__("solob_flow.sales", fromlist=["sales_draft"]).sales_draft,
        "sales_record_send": __import__("solob_flow.sales", fromlist=["sales_record_send"]).sales_record_send,
        "sales_close_lost": __import__("solob_flow.sales", fromlist=["sales_close_lost"]).sales_close_lost,
        "sales_create_project": __import__("solob_flow.sales", fromlist=["sales_create_project"]).sales_create_project,
        "finance_extract": fin.finance_extract,
        "finance_reconcile": fin.finance_reconcile,
        "finance_anomalies": fin.finance_anomalies,
        "finance_simulate_payment": fin.finance_simulate_payment,
        "finance_plan_reminder": fin.finance_plan_reminder,
        "finance_confirm_statement": fin.finance_confirm_statement,
        "finance_record_support": fin.finance_record_support,
        "finance_close_refused": fin.finance_close_refused,
        "finance_open_batch": fin.finance_open_batch,
        "finance_simulate_payout": fin.finance_simulate_payout,
        "finance_batch_refused": fin.finance_batch_refused,
        "support_intake": ops.support_intake,
        "support_triage": ops.support_triage,
        "support_investigate": ops.support_investigate,
        "support_propose": ops.support_propose,
        "support_risk": ops.support_risk,
        "support_hold_reply": ops.support_hold_reply,
        "support_close_refused": ops.support_close_refused,
        "purchase_intake": ops.purchase_intake,
        "purchase_control": ops.purchase_control,
        "purchase_draft_rfq": ops.purchase_draft_rfq,
        "purchase_compare": ops.purchase_compare,
        "purchase_explain": ops.purchase_explain,
        "purchase_place_order": ops.purchase_place_order,
        "purchase_track": ops.purchase_track,
        "purchase_note_delay": ops.purchase_note_delay,
        "purchase_close_refused": ops.purchase_close_refused,
    }.get(name)
    if fn is None:
        raise FlowError(500, "UNKNOWN_HANDLER", f"Gestionnaire inconnu : {name}")
    return fn(conn, inst)


def intake(conn, inst: Instance) -> dict:
    inquiry = conn.execute("SELECT * FROM public_inquiries WHERE id=%s", (inst.subject_id,)).fetchone()
    if not inquiry or inquiry["kind"] != "talent":
        raise FlowError(404, "INQUIRY_NOT_FOUND", "Candidature introuvable.")
    code = parse_language(inquiry["languages"] or "")
    user_id, conflict = _ensure_contributor(conn, inquiry)
    return {
        "full_name": inquiry["full_name"],
        "email": inquiry["email"],
        "place": inquiry["organization"] or "",
        "languages_raw": inquiry["languages"],
        "language_code": code,
        "skills": inquiry["skills"],
        "availability": inquiry["availability"],
        "message": inquiry["message"] or "",
        "talent_user_id": user_id,
        "account_conflict": conflict,
        "language_verified": False,
        "test_assigned": False,
    }


def _ensure_contributor(conn, inquiry) -> tuple[str | None, bool]:
    row = conn.execute("SELECT id, role, is_active FROM users WHERE email=%s", (inquiry["email"],)).fetchone()
    if row:
        if row["role"] == "contributor" and row["is_active"]:
            _save_profile(conn, row["id"], inquiry, parse_language(inquiry["languages"] or ""))
            return row["id"], False
        return None, True
    uid = new_id("usr")
    # Not a password. Login stays impossible until a person sets one through the normal account flow.
    conn.execute(
        """INSERT INTO users (id, email, password_hash, full_name, role, pillar, preferred_ui_lang, country_code)
           VALUES (%s,%s,%s,%s,'contributor','business','fr','BJ')""",
        (uid, inquiry["email"], "!flow-nologin!" + secrets.token_hex(16), inquiry["full_name"]),
    )
    _save_profile(conn, uid, inquiry, parse_language(inquiry["languages"] or ""))
    return uid, False


def _save_profile(conn, user_id: str, inquiry, code: str | None) -> None:
    place = (inquiry["organization"] or "").strip() or "Non indiqué"
    headline = (inquiry["skills"] or "Candidature staffing").strip()[:180]
    langs = json.dumps([code] if code else [])
    skills = json.dumps([inquiry["skills"]])
    status = AVAILABILITY.get(inquiry["availability"] or "", "AVAILABLE")
    existing = conn.execute("SELECT id FROM talent_profiles WHERE user_id=%s", (user_id,)).fetchone()
    if existing:
        conn.execute(
            """UPDATE talent_profiles SET headline=%s, country=%s, native_languages_json=%s::jsonb,
               skills_json=%s::jsonb, availability_status=%s, updated_at=NOW() WHERE user_id=%s""",
            (headline, place[:80], langs, skills, status, user_id),
        )
        return
    conn.execute(
        """INSERT INTO talent_profiles
           (id, user_id, headline, country, native_languages_json, skills_json, availability_status)
           VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)""",
        (new_id("tal"), user_id, headline, place[:80], langs, skills, status),
    )


def draft_offer(conn, inst: Instance) -> dict:
    del conn
    skills = str(inst.context.get("skills") or "").strip()
    languages = str(inst.context.get("languages_raw") or inst.context.get("language_code") or "").strip()
    availability = str(inst.context.get("availability") or "").strip()
    message = str(inst.context.get("message") or "").strip()
    text = (
        "Offre rédigée à partir de la candidature. Aucun tarif : staffing.offer.rate_usd n'est pas configuré.\n"
        f"Langues indiquées : {languages or 'non indiquées'}.\n"
        f"Disponibilité indiquée : {availability or 'non indiquée'}.\n"
        f"Compétences indiquées : {skills or 'non indiquées'}.\n"
        f"Message : {message or 'non indiqué'}."
    )
    return {"offer_text": text, "draft_text": text}


def screen_candidate(conn, inst: Instance) -> dict:
    del conn
    skills = str(inst.context.get("skills") or "").strip()
    message = str(inst.context.get("message") or "").strip()
    source = skills or message
    if source:
        excerpt = source[:240]
        summary = f"Résumé cité du texte fourni : « {excerpt} »"
    else:
        summary = "Aucun CV n'est joint. Le texte de compétence est vide."
    checks = [
        ("langue déclarée", bool(inst.context.get("language_code")), "Une langue est reconnue dans la candidature.", "Aucune langue reconnue. Le contrôle ne peut pas être assigné."),
        ("disponibilité", bool(str(inst.context.get("availability") or "").strip()), "La disponibilité est indiquée.", "La disponibilité n'est pas indiquée."),
        ("fuseau", False, "Le fuseau est indiqué.", "Le fuseau n'est pas indiqué. staffing.timezone n'est pas configuré."),
        ("compétences", bool(skills), "Des compétences sont écrites dans la candidature.", "Aucune compétence n'est écrite."),
    ]
    score = int(round(100 * sum(1 for _, ok, _, _ in checks if ok) / len(checks)))
    reasons = [yes if ok else no for _, ok, yes, no in checks]
    return {"cv_summary": summary, "screen_score": score, "screen_reasons": reasons}


def open_onboarding(conn, inst: Instance) -> dict:
    items = (
        ("contract", "Contrat : à confirmer par une personne. Aucun modèle n'est configuré."),
        ("consent", "Consentement des données : à confirmer par une personne."),
        ("payment", "Paiement : aucun virement. staffing.mobile_money n'est pas configuré."),
    )
    for key, label in items:
        conn.execute(
            """INSERT INTO staffing_checklist_items (id, instance_id, item_key, label)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (instance_id, item_key) DO NOTHING""",
            (new_id("chk"), inst.id, key, label),
        )
    conn.execute(
        """UPDATE staffing_checklist_items
           SET confirmed_by=NULL, confirmed_at=NULL
           WHERE instance_id=%s""",
        (inst.id,),
    )
    conn.execute(
        """UPDATE human_tasks
           SET status='pending', reason=NULL, decided_by=NULL, decided_at=NULL
           WHERE instance_id=%s AND step='onboarding'""",
        (inst.id,),
    )
    return {"onboarding_opened": True}


def assign_language_test(conn, inst: Instance) -> dict:
    code = inst.context.get("language_code")
    uid = inst.context.get("talent_user_id")
    if not code or not uid:
        return {"test_assigned": False, "language_verified": False}
    questions = questions_for(code)
    eid = new_id("exr")
    criteria = [
        {"id": "crit_1", "label": "Termes demandés", "weightPoints": 10, "description": questions[0]["criterion"]},
        {"id": "crit_2", "label": "Termes demandés", "weightPoints": 10, "description": questions[1]["criterion"]},
    ]
    conn.execute(
        """INSERT INTO school_exercises
           (id, creator_user_id, title, difficulty, questions_json, marking_criteria_json, max_score, ai_mode)
           VALUES (%s,%s,%s,'FOUNDATION',%s::jsonb,%s::jsonb,20.00,'MOCK_DEMO')""",
        (eid, uid, f"Contrôle de langue ({code})", json.dumps(questions), json.dumps(criteria)),
    )
    prompts = [{"id": q["id"], "prompt": q["prompt"]} for q in questions]
    return {"test_assigned": True, "exercise_id": eid, "prompts": prompts}


def score_language_test(conn, inst: Instance) -> dict:
    eid = inst.context.get("exercise_id")
    uid = inst.context.get("talent_user_id")
    code = inst.context.get("language_code")
    if not eid or not uid or not code:
        raise FlowError(409, "TEST_NOT_ASSIGNED", "Aucun contrôle de langue n'est associé à ce dossier.")
    exercise = conn.execute("SELECT questions_json, max_score FROM school_exercises WHERE id=%s", (eid,)).fetchone()
    if not exercise:
        raise FlowError(404, "EXERCISE_NOT_FOUND", "Le contrôle School est introuvable.")
    questions = exercise["questions_json"]
    if isinstance(questions, str):
        questions = json.loads(questions)
    existing = conn.execute(
        "SELECT id, score, max_score, percentage FROM school_exercise_submissions WHERE exercise_id=%s AND student_user_id=%s",
        (eid, uid),
    ).fetchone()
    if existing:
        pct = float(existing["percentage"])
        passed = pct >= PASSING_PERCENT
        return _attempt_outcome(conn, inst, passed, pct, float(existing["score"]), float(existing["max_score"]), existing["id"], None)
    answers_map = inst.context.get("answers") or {}
    answers = [str((answers_map.get(q["id"]) or "")).strip() for q in questions]
    result = grade(questions, answers, float(exercise["max_score"] or 20))
    total, pct = float(result["score"]), float(result["percent"])
    passed = pct >= PASSING_PERCENT
    feedback = (
        f"Contrôle automatique : {pct:g} %. Le seuil du barème existant ({PASSING_PERCENT}) est atteint."
        if passed
        else f"Contrôle automatique : {pct:g} %. Le seuil du barème existant ({PASSING_PERCENT}) n'est pas atteint."
    )
    note = "Correction du moteur School (solob-grade). Ce n'est pas une certification externe."
    sid = new_id("sub")
    conn.execute(
        """INSERT INTO school_exercise_submissions
           (id, exercise_id, student_user_id, answers_json, score, max_score, percentage, corrections_json,
            overall_feedback, uncertainty_note, ai_mode)
           VALUES (%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb,%s,%s,'MOCK_DEMO')""",
        (sid, eid, uid, json.dumps(answers_map), total, float(exercise["max_score"] or 20), pct, json.dumps(result), feedback, note),
    )
    aid = new_id("asr")
    conn.execute(
        """INSERT INTO talent_assessments
           (id, talent_user_id, assessment_type, language_code, skill_name, score, passing_score, passed, notes)
           VALUES (%s,%s,'LANGUAGE_PROFICIENCY',%s,%s,%s,%s,%s,%s)""",
        (aid, uid, code, "Contrôle School", pct, PASSING_PERCENT, passed, f"exercise:{eid}"),
    )
    _audit(
        conn,
        None,
        None,
        "TALENT_ASSESSMENT_RECORDED",
        "TALENT_ASSESSMENT",
        aid,
        "SUCCESS",
        {"talentUserId": uid, "languageCode": code, "score": pct, "passingScore": PASSING_PERCENT, "passed": passed, "source": "school_grader"},
    )
    return _attempt_outcome(conn, inst, passed, pct, total, float(exercise["max_score"] or 20), sid, aid)


def _attempt_outcome(conn, inst: Instance, passed: bool, pct: float, score: float, max_score: float, submission_id, assessment_id) -> dict:
    used = int(inst.context.get("attempts_used") or 0) + 1
    if used > MAX_LANGUAGE_ATTEMPTS:
        raise FlowError(409, "NO_ATTEMPTS_LEFT", "Les deux tentatives de contrôle ont déjà été utilisées.")
    conn.execute(
        """INSERT INTO flow_attempts (id, instance_id, step, attempt_no, score_percent, passed)
           VALUES (%s,%s,'language_test',%s,%s,%s)
           ON CONFLICT (instance_id, step, attempt_no) DO NOTHING""",
        (new_id("att"), inst.id, used, pct, passed),
    )
    history = list(inst.context.get("attempt_history") or [])
    history.append({"attempt": used, "scorePercent": pct, "passed": passed})
    out = {
        "_drop": ["answers"],
        "submission_id": submission_id,
        "score": score,
        "max_score": max_score,
        "score_percent": pct,
        "attempts_used": used,
        "attempts_remaining": max(0, MAX_LANGUAGE_ATTEMPTS - used),
        "attempt_history": history,
        "language_verified": bool(passed or inst.context.get("language_verified")),
        "test_assigned": False,
    }
    if assessment_id:
        out["assessment_id"] = assessment_id
    if not passed and used >= MAX_LANGUAGE_ATTEMPTS:
        out["decision"] = "reject"
        out["decision_reason"] = "Le contrôle de langue n'a pas été réussi après deux tentatives."
    return out


def assign_mission(conn, inst: Instance) -> dict:
    uid = inst.context.get("talent_user_id")
    code = inst.context.get("language_code")
    approver = inst.context.get("approved_by")
    role = inst.context.get("approved_by_role") or "operator"
    approver_row = conn.execute("SELECT email, role, is_active FROM users WHERE id=%s", (approver,)).fetchone() if approver else None
    if not approver_row or not approver_row["is_active"]:
        raise FlowError(409, "APPROVER_REQUIRED", "L'approbation n'est pas rattachée à un compte actif.")
    role = approver_row["role"]
    if inst.context.get("task_id"):
        _sync_pending_mission_amount(conn, inst)
        return {
            "task_id": inst.context["task_id"],
            "project_id": inst.context.get("project_id"),
            "currency": inst.context.get("currency") or "USD",
            "amount_minor": inst.context.get("amount_minor"),
        }
    verified = conn.execute(
        """SELECT 1 FROM talent_assessments
           WHERE talent_user_id=%s AND assessment_type='LANGUAGE_PROFICIENCY'
             AND lower(language_code)=%s AND passed=TRUE""",
        (uid, (code or "").lower()),
    ).fetchone()
    if not uid or not code or not verified or not inst.context.get("language_verified"):
        _audit(
            conn,
            approver,
            role,
            "TASK_ASSIGNMENT_BLOCKED_UNVERIFIED_LANGUAGE",
            "PROJECT",
            inst.id,
            "DENIED",
            {"contributorUserId": uid, "requiredLanguage": code},
        )
        raise FlowError(409, "UNVERIFIED_LANGUAGE_PROFICIENCY", "La règle interdit d'affecter une mission sans langue vérifiée.")
    finance_id = inst.context.get("finance_approved_by")
    amount = inst.context.get("amount_minor")
    currency = inst.context.get("currency") or "USD"
    if finance_id is None or amount is None or currency != "USD":
        raise FlowError(409, "FINANCE_APPROVAL_REQUIRED", "La comptabilité doit approuver le montant en dollars avant l'affectation.")
    amount = int(amount)
    if amount < 0:
        raise FlowError(400, "INVALID_AMOUNT", "Le montant doit être un entier de cents positif ou nul, saisi par une personne.")
    finance_row = conn.execute("SELECT id, role, is_active FROM users WHERE id=%s", (finance_id,)).fetchone()
    if not finance_row or finance_row["role"] != "finance" or not finance_row["is_active"]:
        raise FlowError(403, "FINANCE_ROLE_REQUIRED", "Seul le rôle Comptabilité et Finance peut approuver un montant.")
    org_id = "org_solob_staffing_internal"
    from .org import bind_org
    conn.execute(
        """INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
           VALUES (%s, %s, 'SOLOB Staffing', 'BJ', 'staffing', %s, 'USD', FALSE)
           ON CONFLICT (id) DO NOTHING""",
        (org_id, finance_id, approver_row["email"]),
    )
    bind_org(conn, inst.id, org_id)
    pid = new_id("prj")
    conn.execute(
        """INSERT INTO business_projects
           (id, organization_id, client_user_id, title, service_mode, service_category, status, description,
            deliverables_spec, acceptance_criteria, target_languages_json, amount_minor, estimated_amount_minor, currency)
           VALUES (%s,%s,%s,%s,'QUALIFIED_TALENT_PROVISION','TRANSLATION_LINGUISTIC_VALIDATION','IN_EXECUTION',%s,%s,%s,%s::jsonb,%s,%s,'USD')""",
        (
            pid,
            org_id,
            approver,
            f"Mission interne — {code}",
            "Mission interne SOLOB Staffing. Le montant a été saisi par une personne et approuvé par la comptabilité. Ce n'est pas une commande d'un client nommé.",
            "Présence de la personne sur la mission interne, pour la langue vérifiée.",
            "La langue du contrôle School est vérifiée et une personne a approuvé l'affectation.",
            json.dumps([code]),
            amount,
            amount,
        ),
    )
    team_id = new_id("tem")
    conn.execute(
        "INSERT INTO project_teams (id, project_id, name, lead_operator_id) VALUES (%s,%s,%s,%s)",
        (team_id, pid, "Équipe staffing interne", approver),
    )
    conn.execute(
        """INSERT INTO project_team_members
           (id, team_id, project_id, user_id, member_role, match_score, match_explanation_json, assigned_by_user_id)
           VALUES (%s,%s,%s,%s,'CONTRIBUTOR',0,%s::jsonb,%s)""",
        (
            new_id("ptm"),
            team_id,
            pid,
            uid,
            json.dumps({"source": "human_approval", "languageVerified": True, "financeApproved": True, "currency": "USD", "matchScore": "not_computed"}),
            approver,
        ),
    )
    task_id = new_id("tsk")
    conn.execute(
        """INSERT INTO business_tasks
           (id, project_id, assigned_contributor_id, assigned_reviewer_id, title, instructions, language_code,
            status, amount_minor, currency, created_by_user_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,'ASSIGNED',%s,'USD',%s)""",
        (
            task_id,
            pid,
            uid,
            approver,
            f"Mission interne ({code})",
            "Mission interne de staffing. La langue a été contrôlée par le moteur School. Le montant en dollars a été approuvé par la comptabilité. Aucun virement n'est lancé.",
            code,
            amount,
            approver,
        ),
    )
    comp_id = new_id("cmp")
    conn.execute(
        """INSERT INTO compensation_records
           (id, project_id, task_id, contributor_user_id, amount_minor, currency, payment_status, provider_mode, approved_by_user_id, audit_note)
           VALUES (%s,%s,%s,%s,%s,'USD','PENDING','DISABLED_NO_LIVE_TRANSFER',%s,%s)""",
        (comp_id, pid, task_id, uid, amount, finance_id, "Montant saisi par une personne et approuvé par Comptabilité et Finance. Aucun virement."),
    )
    _notify(
        conn,
        uid,
        "TASK_ASSIGNED",
        "Mission assignée",
        f"Une mission interne vous est assignée pour la langue {code}. Le montant a été approuvé par la comptabilité. Aucun virement n'est lancé.",
    )
    _audit(
        conn,
        approver,
        role,
        "TASK_CREATED_AND_ASSIGNED",
        "TASK",
        task_id,
        "SUCCESS",
        {"projectId": pid, "assignedContributorId": uid, "languageCode": code, "amountMinor": amount, "currency": "USD", "financeApprovedBy": finance_id},
    )
    return {
        "task_id": task_id,
        "project_id": pid,
        "compensation_id": comp_id,
        "amount_minor": amount,
        "currency": "USD",
    }


def _sync_pending_mission_amount(conn, inst: Instance) -> None:
    """Restamp the approved amount on a mission that already exists. Pending payments only."""
    task_id = inst.context.get("task_id")
    amount = inst.context.get("amount_minor")
    finance_id = inst.context.get("finance_approved_by")
    if not task_id or amount is None or not finance_id:
        return
    amount = int(amount)
    conn.execute(
        "UPDATE business_tasks SET amount_minor=%s, currency='USD' WHERE id=%s",
        (amount, task_id),
    )
    conn.execute(
        """UPDATE compensation_records
           SET amount_minor=%s, currency='USD', approved_by_user_id=%s, updated_at=now(),
               audit_note=%s
           WHERE task_id=%s AND payment_status='PENDING'""",
        (
            amount,
            finance_id,
            "Montant saisi par une personne et approuvé par Comptabilité et Finance. Aucun virement.",
            task_id,
        ),
    )
    project_id = inst.context.get("project_id")
    if project_id:
        conn.execute(
            "UPDATE business_projects SET amount_minor=%s, estimated_amount_minor=%s, currency='USD' WHERE id=%s",
            (amount, amount, project_id),
        )


def notify_rejection(conn, inst: Instance) -> dict:
    reason = (inst.context.get("decision_reason") or "").strip()
    uid = inst.context.get("talent_user_id")
    if uid:
        _notify(conn, uid, "APPLICATION_REJECTED", "Candidature non retenue", reason or "La candidature n'est pas retenue.")
        return {"notification_sent": True}
    return {"notification_sent": False, "notification_skipped": "no_talent_user"}


def _notify(conn, user_id: str, category: str, title: str, message: str) -> None:
    conn.execute(
        "INSERT INTO notifications (id, user_id, category, title, message, link_path) VALUES (%s,%s,%s,%s,%s,'/staffing/suivi')",
        (new_id("ntf"), user_id, category, title, message),
    )


def _audit(conn, actor_id, actor_role, action, target_type, target_id, status, meta, before=None, after=None) -> None:
    conn.execute(
        """INSERT INTO audit_events
           (id, actor_user_id, actor_role, pillar, action, target_type, target_id, status,
            redacted_metadata_json, before_state, after_state)
           VALUES (%s,%s,%s,'business',%s,%s,%s,%s,%s,%s,%s)""",
        (
            new_id("aud"), actor_id, actor_role, action, target_type, target_id, status, Json(meta),
            None if before is None else Json(before),
            None if after is None else Json(after),
        ),
    )
