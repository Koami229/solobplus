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
    ("statement_reviewed", 1, "Une personne autre que le demandeur valide le relevé. Aucun seuil."),
    ("support_reviewed", 1, "Une personne autre que le demandeur enregistre le bon ou la réception."),
    ("dossier_needs_amount", 1, "Une personne autre que le demandeur envoie la facture à la comptabilité."),
    ("payable_approved", 1, "Facture fournisseur : montant en USD approuvé par une personne autre que le demandeur. Aucun seuil."),
    ("receivable_approved", 1, "Facture client : montant en USD approuvé par une personne autre que le demandeur. Aucun seuil."),
    ("first_batch_ready", 1, "Un premier validateur, distinct du demandeur, approuve le lot simulé."),
    ("second_batch_ready", 1, "Un second validateur, distinct du premier et du demandeur, approuve le lot simulé."),
    ("ticket_needs_finance", 1, "Le ticket cite un paiement. La comptabilité valide le montant. Aucun seuil."),
    ("ticket_amount_ready", 1, "Le montant cité du ticket est en USD et une personne autre que le demandeur l'approuve."),
    ("reply_ready", 1, "Une personne autre que le demandeur valide la réponse. Aucun message n'est envoyé."),
    ("purchase_amount_ready", 1, "Le montant cité de l'achat est en USD et une personne autre que le demandeur l'approuve. Aucun seuil."),
    ("purchase_late", 1, "La date de livraison citée est déjà dépassée. Aucun délai de relance n'est inventé."),
    ("delay_acknowledged", 1, "Une personne autre que le demandeur constate le retard. Aucun message n'est envoyé."),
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
    if name == "statement_reviewed":
        return _reviewed(ctx, decision, reason) and ctx.get("direction") == "statement"
    if name == "support_reviewed":
        return _reviewed(ctx, decision, reason) and ctx.get("direction") in ("purchase_order", "receipt")
    if name == "dossier_needs_amount":
        return _reviewed(ctx, decision, reason) and ctx.get("direction") in ("payable", "receivable")
    if name == "payable_approved":
        return _finance_amount(ctx, decision) and ctx.get("direction") == "payable" and _not_submitter(ctx, "finance_approved_by")
    if name == "receivable_approved":
        return _finance_amount(ctx, decision) and ctx.get("direction") == "receivable" and _not_submitter(ctx, "finance_approved_by")
    if name == "first_batch_ready":
        return (
            decision == "approve"
            and bool(ctx.get("first_approver"))
            and ctx.get("first_approver") != ctx.get("opened_by")
            and int(ctx.get("batch_count") or 0) > 0
        )
    if name == "second_batch_ready":
        return (
            decision == "approve"
            and bool(ctx.get("second_approver"))
            and ctx.get("second_approver") != ctx.get("opened_by")
            and ctx.get("second_approver") != ctx.get("first_approver")
        )
    if name == "ticket_needs_finance":
        return ctx.get("risk") == "money"
    if name == "ticket_amount_ready":
        return _finance_amount(ctx, decision) and _not_submitter(ctx, "finance_approved_by") and _anomalies_ack(ctx, reason)
    if name == "reply_ready":
        ready = (
            decision == "approve"
            and bool(ctx.get("reviewed_by"))
            and ctx.get("reviewed_by") != ctx.get("submitted_by")
            and bool(str(ctx.get("draft_text") or "").strip())
        )
        if ctx.get("risk") == "high" and not (reason and str(reason).strip()):
            return False
        return ready
    if name == "purchase_amount_ready":
        return _finance_amount(ctx, decision) and _not_submitter(ctx, "finance_approved_by") and _anomalies_ack(ctx, reason)
    if name == "purchase_late":
        return bool(ctx.get("late"))
    if name == "delay_acknowledged":
        return (
            decision == "approve"
            and bool(reason and str(reason).strip())
            and bool(ctx.get("reviewed_by"))
            and ctx.get("reviewed_by") != ctx.get("submitted_by")
        )
    raise FlowError(500, "UNKNOWN_GUARD", f"Garde inconnue : {name}")


def _anomalies_ack(ctx: dict, reason: str | None) -> bool:
    codes = ctx.get("anomaly_codes") or []
    if codes and not (reason and str(reason).strip()):
        return False
    return True


def _reviewed(ctx: dict, decision: str | None, reason: str | None) -> bool:
    return (
        decision == "approve"
        and bool(ctx.get("reviewed_by"))
        and ctx.get("reviewed_by") != ctx.get("submitted_by")
        and _anomalies_ack(ctx, reason)
    )


def _finance_amount(ctx: dict, decision: str | None) -> bool:
    return (
        decision == "approve"
        and ctx.get("amount_minor") is not None
        and ctx.get("currency") == "USD"
        and bool(ctx.get("finance_approved_by"))
    )


def _not_submitter(ctx: dict, key: str) -> bool:
    return bool(ctx.get(key)) and ctx.get(key) != ctx.get("submitted_by")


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
        if decision == "approve" and step.key == "finance_review":
            if ctx.get("reviewed_by") and ctx.get("reviewed_by") == ctx.get("submitted_by"):
                raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre dossier.")
            if ctx.get("anomaly_codes") and not (reason and str(reason).strip()):
                raise FlowError(400, "ANOMALY_ACK", "Une anomalie est signalée. Indiquez le motif de la validation.")
            raise FlowError(409, "REVIEW_REQUIRED", "Cette pièce ne peut pas avancer ainsi.")
        if decision == "approve" and step.key == "finance_amount" and ctx.get("finance_approved_by") == ctx.get("submitted_by"):
            raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre dossier.")
        if decision == "approve" and step.key == "finance_amount" and ctx.get("domain") in ("support", "purchase") and ctx.get("anomaly_codes") and not (reason and str(reason).strip()):
            raise FlowError(400, "ANOMALY_ACK", "Une anomalie est signalée. Indiquez le motif de la validation.")
        if decision == "approve" and step.key == "finance_amount":
            raise FlowError(409, "AMOUNT_REQUIRED", "Le montant en dollars doit être saisi avant l'approbation de la comptabilité.")
        if decision == "approve" and step.key == "reply_review":
            if ctx.get("reviewed_by") == ctx.get("submitted_by"):
                raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre ticket.")
            if ctx.get("risk") == "high" and not (reason and str(reason).strip()):
                raise FlowError(400, "REASON_REQUIRED", "Le risque élevé demande un motif. Aucun message n'est envoyé.")
            raise FlowError(409, "DRAFT_REQUIRED", "La réponse proposée doit être relue. Aucun message n'est envoyé.")
        if decision == "approve" and step.key == "delay_review":
            if ctx.get("reviewed_by") == ctx.get("submitted_by"):
                raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne constate pas son propre retard.")
            raise FlowError(400, "REASON_REQUIRED", "Indiquez le constat de retard. Aucun message n'est envoyé.")
        if decision == "approve" and step.key == "first_approval":
            if ctx.get("first_approver") == ctx.get("opened_by"):
                raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre lot.")
            raise FlowError(409, "BATCH_REQUIRED", "Le lot n'est pas prêt pour un premier accord.")
        if decision == "approve" and step.key == "second_approval":
            if ctx.get("second_approver") == ctx.get("first_approver"):
                raise FlowError(409, "DISTINCT_APPROVER", "Le second accord est une autre personne que la première.")
            if ctx.get("second_approver") == ctx.get("opened_by"):
                raise FlowError(403, "SELF_APPROVAL_FORBIDDEN", "Le demandeur ne valide pas son propre lot.")
            raise FlowError(409, "BATCH_REQUIRED", "Le lot n'est pas prêt pour le second accord.")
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
