"""Workflow graphs are loaded from workflows/*.yaml. This module does not define a second graph."""
from __future__ import annotations
import os
from pathlib import Path

import yaml

from .engine import ARCH_STEP_TYPES, RULES, Definition, Step, Transition, validate
from .errors import FlowError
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


def _one_step(item: dict) -> Step:
    key = item["key"]
    if item.get("kind") == "terminal":
        if item.get("type") not in (None, "terminal"):
            raise FlowError(500, "INVALID_STEP_TYPE", f"L'étape {key} est terminale.")
        return Step(key, "terminal", None, _transitions(item), None)
    arch = item.get("type")
    if arch not in ARCH_STEP_TYPES:
        raise FlowError(500, "INVALID_STEP_TYPE", f"Type d'étape inconnu pour {key}.")
    kind = item.get("kind")
    if arch == "humain" and kind not in ("human", "wait"):
        raise FlowError(500, "INVALID_STEP_TYPE", f"L'étape humaine {key} est mal déclarée.")
    if arch == "minuteur" and kind != "wait":
        raise FlowError(500, "INVALID_STEP_TYPE", f"Le minuteur {key} doit attendre.")
    if arch in ("ia", "regle", "action", "sous_flux") and kind != "system":
        raise FlowError(500, "INVALID_STEP_TYPE", f"L'étape {key} doit être exécutée par le moteur.")
    handler = item.get("handler")
    if kind == "system" and not handler:
        raise FlowError(500, "INVALID_STEP_TYPE", f"L'étape {key} n'a pas de traitement.")
    return Step(key, kind, handler, _transitions(item), arch)


def parse_yaml(text: str) -> Definition:
    raw = yaml.safe_load(text)
    steps = {item["key"]: _one_step(item) for item in raw["steps"]}
    defn = Definition(raw["key"], int(raw["version"]), raw["start"], steps)
    validate(defn)
    return defn


def load_dir(path: Path = WORKFLOWS) -> dict[str, Definition]:
    found: dict[str, Definition] = {}
    for file in sorted(path.glob("*.yaml")):
        defn = parse_yaml(file.read_text())
        found[defn.key] = defn
    if not found:
        raise RuntimeError(f"No workflow YAML in {path}")
    return found


def sync(conn, path: Path = WORKFLOWS) -> None:
    """Store the versioned YAML and the coded rules. A run keeps the version it started with."""
    for file in sorted(path.glob("*.yaml")):
        text = file.read_text()
        raw = yaml.safe_load(text)
        conn.execute(
            """INSERT INTO workflow_definitions (definition_key, version, body)
               VALUES (%s,%s,%s)
               ON CONFLICT (definition_key, version) DO UPDATE SET body=EXCLUDED.body
               WHERE workflow_definitions.body IS DISTINCT FROM EXCLUDED.body""",
            (raw["key"], int(raw["version"]), text),
        )
    for key, version, body in RULES:
        conn.execute(
            """INSERT INTO rules_versions (id, rule_key, version, body)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (rule_key, version) DO UPDATE SET body=EXCLUDED.body
               WHERE rules_versions.body IS DISTINCT FROM EXCLUDED.body""",
            (f"rule_{key}_v{version}", key, version, body),
        )


def load_stored(conn, key: str, version: int) -> Definition | None:
    row = conn.execute(
        "SELECT body FROM workflow_definitions WHERE definition_key=%s AND version=%s",
        (key, version),
    ).fetchone()
    if not row:
        return None
    return parse_yaml(row["body"])


DEFINITIONS = load_dir()
STAFFING = DEFINITIONS["staffing_language_mission"]
SALES = DEFINITIONS["business_sales_quote"]
FINANCE = DEFINITIONS["finance_document"]
PAYOUT = DEFINITIONS["finance_payout_batch"]
SUPPORT = DEFINITIONS["support_ticket"]
PURCHASE = DEFINITIONS["purchase_request"]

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
