"""SOLOB Rédaction. Vultr Serverless Inference when a key is set, otherwise a deterministic draft.

No key is stored in the repository. The check refuses a currency token or a number that is not already in the dossier.
"""
from __future__ import annotations
import json
import os
import re
import urllib.request

from .errors import FlowError

MONEY = ("FCFA", "XOF", "€", "$", "USD")
NUMBER = re.compile(r"\d{2,}")


def assert_grounded(text: str, source: str) -> None:
    for token in MONEY:
        if token in text and token not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite une devise absente du dossier.")
    for number in NUMBER.findall(text):
        if number not in source:
            raise FlowError(409, "INVENTED_TERM", "Le texte cite un nombre absent du dossier.")


def deterministic(facts: dict) -> str:
    org = str(facts.get("organization") or "").strip() or "non indiquée sur le formulaire"
    return (
        "Brouillon déterministe. Aucune clé d'inférence n'est configurée. Aucun prix.\n"
        f"Nom indiqué : {facts.get('full_name') or 'non indiqué'}.\n"
        f"Adresse indiquée : {facts.get('email') or 'non indiquée'}.\n"
        f"Organisation indiquée : {org}.\n"
        f"Service indiqué : {facts.get('service') or 'non indiqué'}.\n"
        f"Langues indiquées : {facts.get('languages') or 'non indiquées'}.\n"
        f"Message : {facts.get('message') or 'non indiqué'}.\n"
        f"{facts.get('research_note') or ''}"
    )


def _vultr(facts: dict) -> str:
    key = (os.environ.get("VULTR_INFERENCE_API_KEY") or "").strip()
    base = (os.environ.get("VULTR_INFERENCE_BASE_URL") or "https://api.vultrinference.com/v1").rstrip("/")
    model = (os.environ.get("VULTR_INFERENCE_MODEL") or "llama-3.1-8b-instruct").strip()
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "Rédige uniquement à partir des faits fournis. N'invente aucun prix, client ni référence."},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
        ],
    }).encode()
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        payload = json.loads(res.read().decode())
    return payload["choices"][0]["message"]["content"]


def draft(facts: dict, source: str) -> tuple[str, str]:
    """Return (text, provider). Provider is vultr, deterministic, or vultr_rejected."""
    if not (os.environ.get("VULTR_INFERENCE_API_KEY") or "").strip():
        text = deterministic(facts)
        assert_grounded(text, source)
        return text, "deterministic"
    try:
        text = _vultr(facts)
        assert_grounded(text, source)
        return text, "vultr"
    except Exception:
        text = deterministic(facts)
        assert_grounded(text, source)
        return text, "vultr_rejected"
