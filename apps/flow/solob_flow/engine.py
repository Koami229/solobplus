"""Pure workflow engine: definitions, guards, transitions. No I/O."""
from __future__ import annotations
from dataclasses import dataclass

from .errors import FlowError

BUSINESS_CATEGORIES = (
    "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION",
    "TRANSLATION_LINGUISTIC_VALIDATION",
    "MULTILINGUAL_DATA_PREP",
    "AI_EVALUATION_MODEL_TESTING",
    "EXPERT_DATA_ANNOTATION_QA",
    "SPECIALIZED_AI_PROJECT_TEAM",
)

UNVERIFIED_MSG = (
    "Aucune affectation : la langue n'est pas vérifiée. "
    "Le contrôle School doit être réussi avant d'assigner une mission."
)
REASON_MSG = "Indiquez le motif du refus."


@dataclass
class Transition:
    to: str
    when: str | None = None


# Executable step types from the architecture. Terminal is an end state, not one of the six.
ARCH_STEP_TYPES = ("ia", "regle", "action", "humain", "minuteur", "sous_flux")

# The guards that already decide. No amount threshold is stored here.
RULES = (
    ("has_language", 1, "La langue, la personne et le contrôle assigné sont présents."),
    ("language_passed", 1, "Le contrôle de langue est réussi."),
    ("retake_available", 1, "Le contrôle n'est pas réussi et il reste une tentative sur deux."),
    ("approved_and_language_verified", 1, "Une personne approuve et la langue est vérifiée."),
    ("finance_amount_ready", 1, "Le montant en USD est saisi et Comptabilité et Finance l'a approuvé. Aucun seuil."),
    ("proposal_ready", 1, "Le brouillon relu n'est pas vide et une personne l'approuve."),
    ("send_requested", 1, "L'envoi est demandé après l'approbation du montant en USD."),
    ("deal_won", 1, "Le dossier est gagné avec un motif et une catégorie déjà prévue."),
    ("deal_lost", 1, "Le dossier est perdu avec un motif."),
    ("rejected", 1, "Le refus a un motif."),
    ("offer_ready", 1, "L'offre rédigée sans tarif est approuvée par une personne."),
    ("test_copy_reviewed", 1, "Une personne a relu la copie après la notation automatique."),
    ("interview_ready", 1, "Une personne a indiqué le créneau. Aucun agenda n'est consulté."),
    ("pooled", 1, "La personne est mise en vivier, avec un motif, sans affectation."),
    ("onboarding_ready", 1, "Le contrat, le consentement et l'absence de virement sont confirmés par une personne."),
)


@dataclass
class Step:
    key: str
    kind: str  # system, wait, human, terminal — how the engine runs the step
    handler: str | None = None
    transitions: tuple[Transition, ...] = ()
    arch_type: str | None = None  # ia, regle, action, humain, minuteur, sous_flux


@dataclass
class Definition:
    key: str
    version: int
    start: str
    steps: dict[str, Step]

    def step(self, key: str) -> Step:
        try:
            return self.steps[key]
        except KeyError as e:
            raise FlowError(500, "UNKNOWN_STEP", f"Étape inconnue : {key}") from e


@dataclass
class Instance:
    id: str
    definition_key: str
    definition_version: int
    subject_type: str
    subject_id: str
    status: str
    current_step: str
    context: dict
    idempotency_key: str

    def clone(self, **kw) -> "Instance":
        data = {
            "id": self.id,
            "definition_key": self.definition_key,
            "definition_version": self.definition_version,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "status": self.status,
            "current_step": self.current_step,
            "context": dict(self.context),
            "idempotency_key": self.idempotency_key,
        }
        data.update(kw)
        if "context" not in kw:
            data["context"] = dict(self.context)
        return Instance(**data)


def guard(name: str, ctx: dict, decision: str | None = None, reason: str | None = None) -> bool:
    if name == "has_language":
        return bool(ctx.get("language_code") and ctx.get("talent_user_id") and ctx.get("test_assigned"))
    if name == "language_passed":
        return bool(ctx.get("language_verified"))
    if name == "retake_available":
        return (not ctx.get("language_verified")) and int(ctx.get("attempts_used") or 0) < 2
    if name == "approved_and_language_verified":
        return decision == "approve" and bool(ctx.get("language_verified"))
    if name == "finance_amount_ready":
        return (
            decision == "approve"
            and ctx.get("amount_minor") is not None
            and ctx.get("currency") == "USD"
            and bool(ctx.get("finance_approved_by"))
        )
    if name == "proposal_ready":
        return decision == "approve" and bool(str(ctx.get("draft_text") or "").strip())
    if name == "send_requested":
        return decision == "send" and bool(ctx.get("finance_approved_by")) and ctx.get("currency") == "USD"
    if name == "deal_won":
        return decision == "won" and bool(reason and str(reason).strip()) and ctx.get("category") in BUSINESS_CATEGORIES
    if name == "deal_lost":
        return decision == "lost" and bool(reason and str(reason).strip())
    if name == "rejected":
        return decision == "reject" and bool(reason and str(reason).strip())
    if name == "offer_ready":
        return decision == "approve" and bool(str(ctx.get("offer_text") or ctx.get("draft_text") or "").strip())
    if name == "test_copy_reviewed":
        return decision == "approve" and bool(ctx.get("language_verified"))
    if name == "interview_ready":
        return decision == "approve" and bool(reason and str(reason).strip())
    if name == "pooled":
        return decision == "pool" and bool(reason and str(reason).strip())
    if name == "onboarding_ready":
        return decision == "approve" and all(ctx.get(key) is True for key in (
            "checklist_contract", "checklist_consent", "checklist_payment",
        ))
    raise FlowError(500, "UNKNOWN_GUARD", f"Garde inconnue : {name}")


def _status_for(step: Step) -> str:
    if step.kind == "human":
        return "waiting_human"
    if step.kind == "wait":
        return "waiting"
    if step.kind == "terminal":
        if step.key == "rejected":
            return "rejected"
        if step.key == "failed":
            return "failed"
        return "completed"
    return "running"


def enter(defn: Definition, inst: Instance, step_key: str, ctx: dict) -> Instance:
    step = defn.step(step_key)
    return inst.clone(status=_status_for(step), current_step=step.key, context=ctx)


def after_handler(defn: Definition, inst: Instance, outcome: dict) -> Instance:
    step = defn.step(inst.current_step)
    if step.kind != "system":
        raise FlowError(409, "NOT_A_SYSTEM_STEP", "Cette étape n'est pas automatique.")
    extra = dict(outcome or {})
    drop = set(extra.pop("_drop", []) or [])
    ctx = {**inst.context, **extra}
    for key in drop:
        ctx.pop(key, None)
    guarded = [t for t in step.transitions if t.when and guard(t.when, ctx)]
    if guarded:
        target = guarded[0].to
    else:
        defaults = [t for t in step.transitions if not t.when]
        if not defaults:
            raise FlowError(500, "NO_TRANSITION", f"Aucune transition depuis {step.key}.")
        target = defaults[0].to
    return enter(defn, inst, target, ctx)


def wakeup(defn: Definition, inst: Instance, ctx: dict) -> Instance:
    step = defn.step(inst.current_step)
    if step.kind != "wait":
        raise FlowError(409, "NOT_WAITING", "Ce dossier n'attend pas de réponse.")
    defaults = [t for t in step.transitions if not t.when]
    if not defaults:
        raise FlowError(500, "NO_TRANSITION", f"Aucune transition depuis {step.key}.")
    return enter(defn, inst, defaults[0].to, ctx)


def decide(defn: Definition, inst: Instance, decision: str, reason: str, extra: dict | None = None) -> Instance:
    step = defn.step(inst.current_step)
    if step.kind != "human":
        raise FlowError(409, "NOT_WAITING_HUMAN", "Ce dossier n'est pas en attente d'une décision humaine.")
    if decision not in ("approve", "reject", "send", "won", "lost", "pool"):
        raise FlowError(400, "UNKNOWN_DECISION", "Décision inconnue.")
    ctx = {**inst.context, **(extra or {})}
    ctx["decision"] = decision
    ctx["decision_reason"] = (reason or "").strip()
    matches = [t for t in step.transitions if t.when and guard(t.when, ctx, decision, reason)]
    if not matches:
        if decision == "approve" and step.key == "offer_review":
            raise FlowError(409, "DRAFT_REQUIRED", "L'offre doit être rédigée avant la validation. Aucun tarif n'est ajouté.")
        if decision == "approve" and step.key == "interview":
            raise FlowError(400, "REASON_REQUIRED", "Indiquez le créneau. Aucun agenda n'est relié.")
        if decision == "approve" and step.key == "onboarding":
            raise FlowError(409, "CHECKLIST_REQUIRED", "Confirmez le contrat, le consentement et l'absence de virement. Aucun paiement n'est lancé.")
        if decision == "approve" and step.key == "finance_amount":
            raise FlowError(409, "AMOUNT_REQUIRED", "Le montant en dollars doit être saisi avant l'approbation de la comptabilité.")
        if decision == "approve" and step.key == "proposal_review":
            raise FlowError(409, "DRAFT_REQUIRED", "Le brouillon doit être relu avant l'approbation.")
        if decision == "won":
            raise FlowError(409, "CATEGORY_REQUIRED", "Choisissez une catégorie Business déjà prévue, puis indiquez le motif.")
        if decision == "approve" and step.key == "human_review":
            raise FlowError(409, "UNVERIFIED_LANGUAGE_PROFICIENCY", UNVERIFIED_MSG)
        if decision == "approve":
            raise FlowError(409, "UNVERIFIED_LANGUAGE_PROFICIENCY", UNVERIFIED_MSG)
        raise FlowError(400, "REASON_REQUIRED", REASON_MSG)
    return enter(defn, inst, matches[0].to, ctx)


def validate(defn: Definition) -> None:
    if defn.start not in defn.steps:
        raise FlowError(500, "INVALID_DEFINITION", "L'étape de départ n'existe pas.")
    seen: set[str] = set()

    def walk(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        step = defn.step(key)
        for t in step.transitions:
            if t.to not in defn.steps:
                raise FlowError(500, "INVALID_DEFINITION", f"Transition vers {t.to} inconnue.")
            walk(t.to)

    walk(defn.start)
    if seen != set(defn.steps):
        missing = set(defn.steps) - seen
        raise FlowError(500, "INVALID_DEFINITION", f"Étapes injoignables : {sorted(missing)}")


def amount_gate(raw: str | None, compensation_cents: int) -> str:
    """Kept so older tests can import it. Approval decisions do not call it.

    There is no amount threshold. Every amount is approved by the finance role.
    """
    del raw, compensation_cents
    return "not_used"
