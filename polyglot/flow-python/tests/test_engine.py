import pytest

from solob_flow.definition import STAFFING, questions_for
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
        "intake", "assign_test", "await_test", "record_result", "human_review",
        "assign_mission", "notify_rejection", "done", "rejected",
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


def test_approve_with_a_verified_language_reaches_assignment():
    inst = decide(STAFFING, _inst(language_verified=True), "approve", "", {"approved_by": "usr_r"})
    assert inst.current_step == "assign_mission"
    assert inst.status == "running"
    assert inst.context["approved_by"] == "usr_r"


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
    assert moved.current_step == "human_review"
    assert "answers" not in moved.context
    assert moved.context["language_verified"] is True


def test_amount_gate_treats_empty_as_unset_and_never_invents_a_threshold():
    assert amount_gate(None, 0) == "unset"
    assert amount_gate("  ", 0) == "unset"
    assert amount_gate("pas-un-nombre", 0) == "invalid"
    assert amount_gate("0", 0) == "within"
    assert amount_gate("0", 1) == "exceeds"


def test_language_test_states_the_terms_the_grader_looks_for():
    prompts = " ".join(q["prompt"] for q in questions_for("fon"))
    assert "fon" in prompts and "langue" in prompts and "moteur" in prompts and "school" in prompts
    assert "FCFA" not in prompts and "€" not in prompts
