"""Explainable talent match. Same additions and half-up tenth as the Java scorer."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP


def _lower(values) -> list[str]:
    return [s.lower() for s in values if s is not None]


def _round1(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def score(target_langs, target_dialects, candidate: dict) -> dict:
    targets = _lower(target_langs)
    dialects = _lower(target_dialects)
    verified = _lower(candidate["verified_languages"])
    claimed = _lower(candidate["claimed_languages"])
    unverified = [lang for lang in claimed if lang not in verified]
    verified_match = [lang for lang in targets if lang in verified]
    claimed_match = [lang for lang in targets if lang in unverified]
    own_dialects = _lower(candidate["dialects"])
    dialect_match = [td for td in dialects if any(td in cd or cd in td for cd in own_dialects)]
    skills = list(candidate["passed_domain_skills"])

    lang = 40.0 if not targets else len(verified_match) / len(targets) * 55.0
    skill = 5.0 if not skills else 25.0
    dial = 10.0 if not dialects else len(dialect_match) / len(dialects) * 10.0
    status = candidate["availability_status"]
    hours = candidate["hours_per_week"]
    avail = 10.0 if status == "AVAILABLE" and hours >= 10 else 3.0
    total = _round1(min(100.0, lang + skill + dial + avail))
    eligible = not targets or bool(verified_match)

    reasons = []
    if verified_match:
        reasons.append("Verified assessment passed for language(s): " + ", ".join(s.upper() for s in verified_match))
    elif claimed_match:
        shown = ", ".join(s.upper() for s in claimed_match)
        reasons.append(
            "Claimed language(s) [" + shown + "] are UNVERIFIED (no passed assessment on record — blocked from verified assignment)"
        )
    else:
        reasons.append("No verified match for target language(s): " + ", ".join(s.upper() for s in targets))
    if skills:
        reasons.append("Passed domain assessments: " + ", ".join(skills))
    if dialect_match:
        reasons.append("Dialect match: " + ", ".join(dialect_match))
    reasons.append(f"Availability: {status} ({hours}h/week)")
    return {"score": total, "eligible": eligible, "reasons": reasons, "unverified": unverified}
