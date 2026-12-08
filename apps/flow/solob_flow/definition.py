"""Workflow graphs are loaded from workflows/*.yaml. This module does not define a second graph."""
from __future__ import annotations
import os
from pathlib import Path

import yaml

from .engine import Definition, Step, Transition, validate
from .language import display_name


def workflows_dir() -> Path:
    env = os.environ.get("SOLOB_WORKFLOWS")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "workflows"
        if (candidate / "staffing_language_mission.yaml").is_file():
            return candidate
    raise RuntimeError("workflows directory not found")


WORKFLOWS = workflows_dir()


def _transitions(raw: dict) -> tuple[Transition, ...]:
    if "transitions" in raw:
        return tuple(Transition(item["to"], item.get("when")) for item in raw["transitions"])
    if "to" in raw:
        return (Transition(raw["to"], raw.get("when")),)
    return ()


def load_dir(path: Path = WORKFLOWS) -> dict[str, Definition]:
    found: dict[str, Definition] = {}
    for file in sorted(path.glob("*.yaml")):
        raw = yaml.safe_load(file.read_text())
        steps = {}
        for item in raw["steps"]:
            steps[item["key"]] = Step(item["key"], item["kind"], item.get("handler"), _transitions(item))
        defn = Definition(raw["key"], int(raw["version"]), raw["start"], steps)
        validate(defn)
        found[defn.key] = defn
    if not found:
        raise RuntimeError(f"No workflow YAML in {path}")
    return found


DEFINITIONS = load_dir()
STAFFING = DEFINITIONS["staffing_language_mission"]
SALES = DEFINITIONS["business_sales_quote"]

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
