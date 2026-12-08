"""Staffing flow: application → School language check → human decision → mission or refusal."""
from __future__ import annotations
from .engine import Definition, Step, Transition, validate
from .language import display_name

STAFFING = Definition(
    key="staffing_language_mission",
    version=2,
    start="intake",
    steps={
        "intake": Step("intake", "system", "intake", (Transition("assign_test"),)),
        "assign_test": Step(
            "assign_test",
            "system",
            "assign_language_test",
            (Transition("await_test", "has_language"), Transition("human_review")),
        ),
        "await_test": Step("await_test", "wait", None, (Transition("record_result"),)),
        "record_result": Step(
            "record_result",
            "system",
            "score_language_test",
            (
                Transition("human_review", "language_passed"),
                Transition("assign_test", "retake_available"),
                Transition("notify_rejection"),
            ),
        ),
        "human_review": Step(
            "human_review",
            "human",
            None,
            (
                Transition("finance_amount", "approved_and_language_verified"),
                Transition("notify_rejection", "rejected"),
            ),
        ),
        "finance_amount": Step(
            "finance_amount",
            "human",
            None,
            (
                Transition("assign_mission", "finance_amount_ready"),
                Transition("notify_rejection", "rejected"),
            ),
        ),
        "assign_mission": Step("assign_mission", "system", "assign_mission", (Transition("done"),)),
        "notify_rejection": Step("notify_rejection", "system", "notify_rejection", (Transition("rejected"),)),
        "done": Step("done", "terminal"),
        "rejected": Step("rejected", "terminal"),
    },
)

validate(STAFFING)

SALES = Definition(
    key="business_sales_quote",
    version=1,
    start="intake",
    steps={
        "intake": Step("intake", "system", "sales_intake", (Transition("qualify"),)),
        "qualify": Step("qualify", "system", "sales_qualify", (Transition("draft"),)),
        "draft": Step("draft", "system", "sales_draft", (Transition("proposal_review"),)),
        "proposal_review": Step(
            "proposal_review",
            "human",
            None,
            (Transition("finance_amount", "proposal_ready"), Transition("close_lost", "rejected")),
        ),
        "finance_amount": Step(
            "finance_amount",
            "human",
            None,
            (Transition("await_send", "finance_amount_ready"), Transition("close_lost", "rejected")),
        ),
        "await_send": Step(
            "await_send",
            "human",
            None,
            (Transition("record_send", "send_requested"), Transition("close_lost", "deal_lost")),
        ),
        "record_send": Step("record_send", "system", "sales_record_send", (Transition("await_outcome"),)),
        "await_outcome": Step(
            "await_outcome",
            "human",
            None,
            (Transition("create_project", "deal_won"), Transition("close_lost", "deal_lost")),
        ),
        "create_project": Step("create_project", "system", "sales_create_project", (Transition("won"),)),
        "close_lost": Step("close_lost", "system", "sales_close_lost", (Transition("lost"),)),
        "won": Step("won", "terminal"),
        "lost": Step("lost", "terminal"),
    },
)

validate(SALES)

DEFINITIONS = {STAFFING.key: STAFFING, SALES.key: SALES}

MAX_LANGUAGE_ATTEMPTS = 2


def questions_for(code: str) -> list[dict]:
    """A School exercise the C++ grader can score. The prompt states the terms it looks for.

    This is an automatic check, not an external language certificate.
    """
    name = display_name(code)
    return [
        {
            "id": "q1",
            "prompt": (
                f"Contrôle de langue ({name}, code {code}). "
                "Le moteur School compte les caractères et les termes indiqués. "
                f"Écrivez au moins quarante caractères et incluez les termes « langue » et « {code} »."
            ),
            "expectedKeywords": ["langue", code],
            "maxPoints": 10,
            "criterion": "La réponse contient les termes demandés et assez de caractères pour le barème du moteur.",
        },
        {
            "id": "q2",
            "prompt": (
                "Deuxième partie du même contrôle. "
                "Écrivez au moins quarante caractères et incluez les termes « moteur » et « school »."
            ),
            "expectedKeywords": ["moteur", "school"],
            "maxPoints": 10,
            "criterion": "La réponse contient les termes demandés et assez de caractères pour le barème du moteur.",
        },
    ]
