import os

import pytest

from solob_flow.errors import FlowError
from solob_flow.redaction import assert_grounded, draft


def test_without_a_key_the_draft_repeats_the_dossier_only(monkeypatch):
    monkeypatch.delenv("VULTR_INFERENCE_API_KEY", raising=False)
    facts = {"full_name": "Awa", "email": "awa@example.org", "message": "Annotation en fon.", "organization": "", "service": "studio", "languages": "fon", "research_note": "Aucune source publique."}
    source = "Awa\nawa@example.org\n\nstudio\nfon\nAnnotation en fon."
    text, provider = draft(facts, source)
    assert provider == "deterministic"
    assert "Awa" in text and "fon" in text
    assert "USD" not in text and "FCFA" not in text


def test_a_number_absent_from_the_dossier_is_refused():
    with pytest.raises(FlowError) as caught:
        assert_grounded("Le devis est 99.", "Annotation en fon")
    assert caught.value.code == "INVENTED_TERM"


def test_a_rejected_model_answer_falls_back(monkeypatch):
    monkeypatch.setenv("VULTR_INFERENCE_API_KEY", "not-a-real-key")

    def invented(_facts):
        return "Acme paie 99 USD."

    monkeypatch.setattr("solob_flow.redaction._vultr", invented)
    text, provider = draft({"full_name": "Awa", "message": "fon"}, "Awa\nfon")
    assert provider == "vultr_rejected"
    assert "99" not in text and "Awa" in text
