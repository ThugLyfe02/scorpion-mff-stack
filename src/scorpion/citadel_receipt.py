"""Input-bound research receipts; no execution or promotion authority."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from .basilisk_assessment import assess
from .basilisk_compound import Artifact, Opportunity
from .basilisk_evidence_capital import Observation
from .basilisk_knowledge_gap import inventory
from .basilisk_knowledge_snapshot import snapshot_digest


@dataclass(frozen=True, slots=True)
class ResearchInput:
    artifacts: tuple[Artifact, ...]
    invalid: frozenset[str]
    observations: tuple[Observation, ...]
    opportunities: tuple[Opportunity, ...]
    budget: int
    claims: tuple[str, ...]
    completed: frozenset[str] = frozenset()


def receipt(inputs: ResearchInput) -> bytes:
    """Recompute a canonical receipt from declared inputs, not authenticated evidence."""
    known = {item.identity for item in inputs.artifacts}
    if not set(inputs.claims) <= known:
        raise ValueError("unregistered claim")
    report = assess(
        artifacts=inputs.artifacts,
        invalid=inputs.invalid,
        observations=inputs.observations,
        opportunities=inputs.opportunities,
        budget=inputs.budget,
        completed=inputs.completed,
    )
    gaps = inventory(report, inputs.claims)
    data = {
        "schema": "scorpion.citadel.receipt.v1",
        "authority": "RESEARCH_ONLY",
        "inputs": {
            "artifacts": [asdict(a) for a in inputs.artifacts],
            "invalid": sorted(inputs.invalid),
            "observations": [asdict(o) for o in inputs.observations],
            "opportunities": [asdict(o) for o in inputs.opportunities],
            "budget": inputs.budget,
            "claims": inputs.claims,
            "completed": sorted(inputs.completed),
        },
        "assessment_sha256": snapshot_digest(report),
        "gaps": [asdict(g) for g in gaps],
    }
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("receipt size")
    return raw


def verify_receipt(raw: bytes, inputs: ResearchInput, expected: str) -> bool:
    """Compare exact recomputation with an externally retained digest."""
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("receipt size")
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError("receipt digest")
    return hashlib.sha256(raw).hexdigest() == expected and raw == receipt(inputs)
