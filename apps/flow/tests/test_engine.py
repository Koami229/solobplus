import pytest

from solob_flow.definition import SALES, STAFFING, questions_for
from solob_flow.engine import UNVERIFIED_MSG, Instance, after_handler, amount_gate, decide, validate
from solob_flow.errors import FlowError
from solob_flow.language import parse_language


def _inst(step="human_review", **ctx):
    base = {"language_code": "fon", "language_verified": False, "talent_user_id": "usr_1", "test_assigned": True}
    base.update(ctx)
    return Instance("flw_1", STAFFING.key, 1, "public_inquiry", "inq_1", "waiting_human", step, base, "inquiry:inq_1")


def test_definition_is_a_dag_covering_every_step():
    validate(STAFFING)
    assert STAFFING.start == "intake"
    assert set(STAFFING.steps) == {
        "intake", "draft_offer", "offer_review", "screen", "assign_test", "await_test", "record_result",
        "test_review", "interview", "human_review", "finance_amount", "open_onboarding", "onboarding",
        "assign_mission", "notify_rejection", "done", "vivier", "rejected",
    }


def test_language_aliases_only_known_names_and_codes():
    assert parse_language("Fon, français") == "fon"
    assert parse_language("Français") == "fra"
    assert parse_language("haoussa") == "hau"
    assert parse_language("ee") == "ee"
    assert parse_language("je parle bien") is None


def test_approve_without_a_verified_language_is_refused():
    with pytest.raises(FlowError) as caught:
        decide(STAFFING, _inst(), "approve", "")
    assert caught.value.code == "UNVERIFIED_LANGUAGE_PROFICIENCY"
    assert caught.value.status == 409
    assert "n'est pas vérifiée" in UNVERIFIED_MSG


def test_approve_with_a_verified_language_waits_for_finance():
    inst = decide(STAFFING, _inst(language_verified=True), "approve", "", {"approved_by": "usr_r"})
    assert inst.current_step == "finance_amount"
    assert inst.status == "waiting_human"
    assert inst.context["approved_by"] == "usr_r"


def test_finance_approval_needs_a_human_amount_and_then_assigns():
    waiting = _inst(step="finance_amount", language_verified=True, amount_minor=None)
    with pytest.raises(FlowError) as caught:
        decide(STAFFING, waiting, "approve", "", {"finance_approved_by": "usr_f"})
    assert caught.value.code == "AMOUNT_REQUIRED"
    ready = _inst(step="finance_amount", language_verified=True, amount_minor=1500, currency="USD")
    moved = decide(STAFFING, ready, "approve", "", {"finance_approved_by": "usr_f"})
    assert moved.current_step == "open_onboarding"
    assert moved.context["amount_minor"] == 1500


def test_a_failed_attempt_can_be_retaken_once():
    first = _inst(step="record_result", status="running", language_verified=False, attempts_used=0)
    retake = after_handler(STAFFING, first, {"language_verified": False, "attempts_used": 1, "test_assigned": False})
    assert retake.current_step == "assign_test"
    second = _inst(step="record_result", status="running", language_verified=False, attempts_used=1)
    stopped = after_handler(
        STAFFING, second,
        {"language_verified": False, "attempts_used": 2, "test_assigned": False, "decision_reason": "deux tentatives"},
    )
    assert stopped.current_step == "notify_rejection"


def test_reject_requires_a_reason_and_then_notifies():
    with pytest.raises(FlowError) as caught:
        decide(STAFFING, _inst(language_verified=True), "reject", "  ")
    assert caught.value.code == "REASON_REQUIRED"
    inst = decide(STAFFING, _inst(language_verified=True), "reject", "Profil hors du besoin décrit.")
    assert inst.current_step == "notify_rejection"
    assert inst.context["decision_reason"] == "Profil hors du besoin décrit."


def test_system_step_without_a_coded_language_goes_to_review():
    inst = _inst(step="assign_test", status="running", language_code=None, talent_user_id=None, test_assigned=False)
    moved = after_handler(STAFFING, inst, {"test_assigned": False})
    assert moved.current_step == "human_review"
    assert moved.status == "waiting_human"


def test_scored_step_drops_the_answers_from_context():
    inst = _inst(step="record_result", status="running", answers={"q1": "secret answer"})
    moved = after_handler(STAFFING, inst, {"_drop": ["answers"], "language_verified": True, "score_percent": 100})
    assert moved.current_step == "test_review"
    assert "answers" not in moved.context
    assert moved.context["language_verified"] is True


def test_amount_gate_is_not_used_for_decisions():
    assert amount_gate(None, 0) == "not_used"
    assert amount_gate("0", 1) == "not_used"


def test_yaml_is_the_only_graph():
    assert list(STAFFING.steps) == [
        "intake", "draft_offer", "offer_review", "screen", "assign_test", "await_test", "record_result",
        "test_review", "interview", "human_review", "finance_amount", "open_onboarding", "onboarding",
        "assign_mission", "notify_rejection", "done", "vivier", "rejected",
    ]
    assert STAFFING.version == 3
    assert SALES.key == "business_sales_quote" and SALES.version == 1
    assert STAFFING.steps["record_result"].arch_type == "regle"
    assert STAFFING.steps["finance_amount"].arch_type == "humain"
    assert STAFFING.steps["await_test"].kind == "wait"
    assert STAFFING.steps["done"].arch_type is None
    assert SALES.steps["draft"].arch_type == "ia"
    assert SALES.steps["qualify"].arch_type == "regle"
    from solob_flow.definition import FINANCE, PAYOUT
    assert FINANCE.key == "finance_document" and FINANCE.version == 1
    assert FINANCE.steps["extract"].arch_type == "ia"
    assert FINANCE.steps["anomalies"].arch_type == "regle"
    assert FINANCE.steps["simulate_payment"].arch_type == "action"
    assert PAYOUT.steps["second_approval"].arch_type == "humain"
    assert PAYOUT.steps["batch_simulated"].arch_type is None
    from solob_flow.definition import PURCHASE, SUPPORT
    assert SUPPORT.steps["triage"].arch_type == "ia" and SUPPORT.steps["risk"].arch_type == "regle"
    assert PURCHASE.steps["compare"].arch_type == "action" and PURCHASE.steps["explain"].arch_type == "ia"


def test_language_test_states_the_terms_the_grader_looks_for():
    prompts = " ".join(q["prompt"] for q in questions_for("fon"))
    assert "fon" in prompts and "langue" in prompts and "moteur" in prompts and "school" in prompts
    assert "FCFA" not in prompts and "€" not in prompts
