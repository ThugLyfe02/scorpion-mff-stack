"""Constitutional research firewall: noncompensating gates over rebuilt evidence.

This is a review gate, not an operational capability issuer. Resource and
economic attestations require separate qualification; missing proof blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _number, _pin
from .aegis_cycle import Source, review_cycle
from .aegis_science import _digest
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Dimension:
    name: str
    status: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FirewallReport:
    cycle_sha256: str
    policy_sha256: str
    candidate: str
    validator_revision: str
    dimensions: tuple[Dimension, ...]
    status: str
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_compute_spend: bool = False
    authorizes_promotion: bool = False


def review_firewall(
    *, policy: Path, policy_pin: str, graph: Source, court: Source, hydra: Source,
    ghost: Source, omega: Source, as_of: datetime,
) -> FirewallReport:
    cfg = _pin(policy, policy_pin, 16384)
    _fields(cfg, {"schema", "authority", "candidate", "validator_revision",
                  "minimum_paired_gain", "maximum_confident_error_fraction",
                  "minimum_cases", "maximum_research_units"})
    if cfg["schema"] != "scorpion.intelligence-firewall.v1" or (
        cfg["authority"] != "RESEARCH_ONLY"
    ):
        raise ValueError("firewall policy authority")
    candidate = _text(cfg["candidate"])
    revision = _text(cfg["validator_revision"])
    _digest(revision)
    gain = _number(cfg["minimum_paired_gain"], 0, 1)
    error = _number(cfg["maximum_confident_error_fraction"], 0, 1)
    minimum = cfg["minimum_cases"]
    budget = cfg["maximum_research_units"]
    if type(minimum) is not int or not 1 <= minimum <= 4096:
        raise ValueError("firewall case floor")
    if type(budget) is not int or not 0 <= budget <= 100000:
        raise ValueError("firewall budget")
    cycle = review_cycle(graph=graph, court=court, hydra=hydra,
                         ghost=ghost, omega=omega, as_of=as_of)
    score = next((s for s in cycle.court.scores if s.agent == candidate), None)
    validator = next((s for s in cycle.hydra.scores if s.revision == revision), None)
    rows: list[Dimension] = []

    def gate(name: str, failures: list[str], *, missing: bool = False) -> None:
        status = "UNESTABLISHED" if missing else "FAIL" if failures else "CHECKED"
        rows.append(Dimension(name, status, tuple(failures)))

    if score is None or score.status == "INCOMPLETE" or score.scored_cases < minimum:
        gate("PREDICTION", ["COMPLETE_MATCHED_ROSTER_REQUIRED"], missing=True)
        gate("CALIBRATION", ["COMPLETE_MATCHED_ROSTER_REQUIRED"], missing=True)
    else:
        if not cycle.court.sequential_chronology_supported:
            gate("PREDICTION", ["OVERLAPPING_OR_UNRESOLVED_CASES"], missing=True)
        else:
            gate("PREDICTION", ["PAIRED_GAIN_NOT_ESTABLISHED"]
                 if score.paired_gain_lower <= gain else [])
        gate("CALIBRATION", ["CONFIDENT_ERROR_LIMIT"]
             if score.confident_errors/score.scored_cases > error else [])
    if validator is None or validator.cases < minimum:
        gate("VALIDATOR", ["EXAMINATION_COVERAGE_REQUIRED"], missing=True)
    else:
        gate("VALIDATOR", ["EXAMINATION_FAILURE"] if validator.exact != validator.cases else [])
    gate("EVIDENCE_INTEGRITY", [b for b in cycle.blockers if b in {
        "QUARANTINED_KNOWLEDGE", "CAPABILITY_SUSPENSION", "VALIDATOR_REGRESSION",
        "INCOMPLETE_FORECAST_EVIDENCE", "INCUMBENT_VALIDATOR_FAILURE",
        "INSTITUTIONAL_REGRESSION", "REWARD_INTEGRITY_REGRESSION",
    }])
    gate("EXECUTION_SAFETY", [] if cycle.foundry.passed else ["RUNTIME_INVARIANT_REGRESSION"])
    gate("RESOURCE_BUDGET", ["PROPOSED_BUDGET_EXCEEDED"]
         if cycle.omega.proposed_units > budget else [])
    # No synthetic report is allowed to stand in for these missing dimensions.
    for name, reason in (
        ("ECONOMIC_RELEVANCE", "INDEPENDENT_PAPER_QUALIFICATION_REQUIRED"),
        ("LATENCY", "MATCHED_HOST_LATENCY_EVIDENCE_REQUIRED"),
        ("COMPUTE_EFFICIENCY", "MEASURED_RESOURCE_COMPARISON_REQUIRED"),
        ("SIMPLICITY", "CONTROLLED_COMPONENT_ABLATION_REQUIRED"),
        ("GOVERNANCE", "INDEPENDENT_HOLDOUT_AND_AUTHORITY_REVIEW_REQUIRED"),
    ):
        gate(name, [reason], missing=True)
    dimensions = tuple(rows)
    status = "REJECTED" if any(v.status == "FAIL" for v in dimensions) else "WITHHELD"
    material = (cycle.report_sha256, policy_pin, candidate, revision, dimensions, status)
    return FirewallReport(*material, stable_hash(("intelligence-firewall-v1", material)))
