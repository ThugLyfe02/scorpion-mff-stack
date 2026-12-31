from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum


class ContradictionState(StrEnum):
    OPEN = "OPEN"
    EXPLAINED_BY_CONTEXT = "EXPLAINED_BY_CONTEXT"
    REQUIRES_EXPERIMENT = "REQUIRES_EXPERIMENT"
    RESOLVED = "RESOLVED"


@dataclass(frozen=True, slots=True)
class BeliefClaim:
    claim_id: str
    direction: int
    mechanism_hash: str
    regime: str
    dataset_hash: str
    evidence_strength: float


@dataclass(frozen=True, slots=True)
class Contradiction:
    contradiction_id: str
    left_claim_id: str
    right_claim_id: str
    state: ContradictionState
    differing_assumptions: tuple[str, ...]
    discriminating_experiments: tuple[str, ...]


def detect_contradiction(left: BeliefClaim, right: BeliefClaim) -> Contradiction | None:
    if left.direction not in (-1, 1) or right.direction not in (-1, 1):
        raise ValueError("claim direction must be -1 or 1")
    if left.direction == right.direction:
        return None
    differences = []
    if left.regime != right.regime:
        differences.append("regime")
    if left.dataset_hash != right.dataset_hash:
        differences.append("dataset")
    if left.mechanism_hash != right.mechanism_hash:
        differences.append("mechanism")
    state = (
        ContradictionState.EXPLAINED_BY_CONTEXT
        if "regime" in differences and left.mechanism_hash == right.mechanism_hash
        else ContradictionState.REQUIRES_EXPERIMENT
    )
    experiments = (
        "matched_regime_replay",
        "alternate_dataset_replication",
        "mechanism_ablation",
    )
    material = {
        "left": left.claim_id,
        "right": right.claim_id,
        "differences": differences,
    }
    identifier = hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return Contradiction(
        identifier,
        left.claim_id,
        right.claim_id,
        state,
        tuple(differences),
        experiments,
    )
