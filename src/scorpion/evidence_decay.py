from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class RevalidationReason(StrEnum):
    FRESH = "FRESH"
    TIME_DECAY = "TIME_DECAY"
    REGIME_CHANGE = "REGIME_CHANGE"
    CONTRADICTION = "CONTRADICTION"
    POLICY_CHANGE = "POLICY_CHANGE"


@dataclass(frozen=True, slots=True)
class EvidenceValidity:
    evidence_id: str
    valid: bool
    reason: RevalidationReason
    next_revalidation_ts_utc: datetime


def evaluate_evidence_validity(
    *,
    evidence_id: str,
    observed_ts_utc: datetime,
    current_regime: str,
    evidence_regime: str,
    policy_fingerprint: str,
    evidence_policy_fingerprint: str,
    contradicted: bool,
    maximum_age: timedelta = timedelta(days=30),
    now: datetime | None = None,
) -> EvidenceValidity:
    if maximum_age <= timedelta(0):
        raise ValueError("maximum_age must be positive")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    observed = observed_ts_utc.astimezone(UTC)
    due = observed + maximum_age
    if contradicted:
        return EvidenceValidity(evidence_id, False, RevalidationReason.CONTRADICTION, current)
    if current_regime != evidence_regime:
        return EvidenceValidity(evidence_id, False, RevalidationReason.REGIME_CHANGE, current)
    if policy_fingerprint != evidence_policy_fingerprint:
        return EvidenceValidity(evidence_id, False, RevalidationReason.POLICY_CHANGE, current)
    if current >= due:
        return EvidenceValidity(evidence_id, False, RevalidationReason.TIME_DECAY, current)
    return EvidenceValidity(evidence_id, True, RevalidationReason.FRESH, due)
