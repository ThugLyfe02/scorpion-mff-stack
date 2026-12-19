from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True, slots=True)
class EvidenceTrustInput:
    evidence_id: str
    provenance_strength: float
    replication_strength: float
    calibration_strength: float
    freshness: float
    contradiction_penalty: float
    sample_strength: float

    def __post_init__(self) -> None:
        values = (
            self.provenance_strength,
            self.replication_strength,
            self.calibration_strength,
            self.freshness,
            self.contradiction_penalty,
            self.sample_strength,
        )
        if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values):
            raise ValueError("trust dimensions must be finite and in [0,1]")


@dataclass(frozen=True, slots=True)
class EpistemicTrust:
    evidence_id: str
    score: float
    status: str
    weakest_dimension: str


def score_epistemic_trust(item: EvidenceTrustInput) -> EpistemicTrust:
    positive = {
        "provenance": item.provenance_strength,
        "replication": item.replication_strength,
        "calibration": item.calibration_strength,
        "freshness": item.freshness,
        "sample": item.sample_strength,
    }
    weighted = (
        0.25 * item.provenance_strength
        + 0.25 * item.replication_strength
        + 0.20 * item.calibration_strength
        + 0.15 * item.freshness
        + 0.15 * item.sample_strength
    )
    score = max(0.0, weighted * (1.0 - 0.85 * item.contradiction_penalty))
    status = (
        "TRUSTED"
        if score >= 0.80
        else "PROVISIONAL"
        if score >= 0.55
        else "WEAK"
        if score >= 0.30
        else "UNTRUSTED"
    )
    weakest = min(positive, key=lambda key: positive[key])
    return EpistemicTrust(item.evidence_id, score, status, weakest)


def freshness_score(
    observed_at: datetime,
    *,
    now: datetime | None = None,
    half_life_days: float = 30.0,
) -> float:
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    observed = observed_at.astimezone(UTC)
    age_days = max(0.0, (current - observed).total_seconds() / 86400.0)
    return float(0.5 ** (age_days / half_life_days))
