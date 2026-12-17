"""Deterministic, chronological quote acquisition batches and aggregate estimates.

No purchases, network access, or performance-based selection. The batch
manifests can only proceed through the existing signed download gate.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .apex_acquisition import (
    Acquisition,
    AcquisitionPolicy,
    Estimate,
    InstrumentBinding,
    plan_acquisition,
    review_budget,
)
from .apex_attestation import MAX_MS, Claim, TrustKey, verify
from .apex_evidence_frontier import Coverage, quote_coverage, receipt_queue
from .apex_futures import Plan, integer
from .apex_receipt_bridge import BridgeReport
from .apex_roster import Disposition, Inventory, admit_roster
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Batch:
    ordinal: int
    signals: tuple[str, ...]
    acquisition: Acquisition
    coverage: Coverage


@dataclass(frozen=True, slots=True)
class BatchPlan:
    admission_sha256: str
    bridge_sha256: str
    policy_sha256: str
    batches: tuple[Batch, ...]
    complete_signals: int
    total_signals: int
    report_sha256: str
    authority: str = "BATCH_METADATA_REVIEW_ONLY"
    authorizes_download: bool = False


def prepare(inventory: Inventory, dispositions: tuple[Disposition, ...], bridge: BridgeReport,
            claim: Claim, reviewer: TrustKey, plan: Plan,
            bindings: tuple[InstrumentBinding, ...], policy: AcquisitionPolicy,
            batch_size: int) -> BatchPlan:
    integer(batch_size, 1, 32)
    if policy.schemas != ("mbp-1",) or not policy.peer_context:
        raise ValueError("four-root MBP-1 policy required")
    if policy.max_requests < batch_size*4 or policy.max_requests > 128:
        raise ValueError("batch policy request bound")
    receipt_queue(inventory, bridge)
    admitted = admit_roster(inventory, dispositions, claim, reviewer)
    inclusions = {d.row: d for d in dispositions if d.action == "INCLUDE"}
    proposals = {d.row: d for d in bridge.proposed_inclusions}
    if any(proposals.get(row) != d for row, d in inclusions.items()):
        raise ValueError("admission not backed by exact corroborated receipt")
    if admitted.signals != plan.signals:
        raise ValueError("plan must preserve entire chronological admission")
    batches: list[Batch] = []
    for index in range(0, len(plan.signals), batch_size):
        cohort = replace(plan, signals=plan.signals[index:index+batch_size])
        acquisition = plan_acquisition(cohort, bindings, policy)
        coverage = quote_coverage(cohort, bindings, policy, acquisition)
        batches.append(Batch(len(batches)+1, tuple(s.identity for s in cohort.signals),
                             acquisition, coverage))
    values = (admitted.report_sha256, bridge.report_sha256, stable_hash(policy), tuple(batches),
              sum(b.coverage.complete_four_root for b in batches), len(plan.signals))
    return BatchPlan(*values, stable_hash(("apex-batch-plan-v1", values)))


@dataclass(frozen=True, slots=True)
class BatchEstimate:
    ordinal: int
    estimates: tuple[Estimate, ...]


@dataclass(frozen=True, slots=True)
class Budget:
    batch_plan_sha256: str
    estimate_sha256: str
    evaluated_ms: int
    estimated_microusd: int
    estimated_bytes: int
    estimated_records: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "AGGREGATE_ESTIMATE_ONLY"
    authorizes_purchase: bool = False
    guarantees_final_charge: bool = False


def aggregate(plan: BatchPlan, policy: AcquisitionPolicy, estimates: tuple[BatchEstimate, ...],
              claim: Claim, reviewer: TrustKey, now_ms: int) -> Budget:
    integer(now_ms, 1, MAX_MS)
    raw = (plan.admission_sha256, plan.bridge_sha256, plan.policy_sha256, plan.batches,
           plan.complete_signals, plan.total_signals)
    pin = stable_hash((plan.report_sha256, estimates))
    verify(claim, reviewer, "apex-batch-estimates", "MARKET_DATA_REVIEWER", pin)
    if (plan.report_sha256 != stable_hash(("apex-batch-plan-v1", raw))
            or plan.policy_sha256 != stable_hash(policy)
            or not claim.signed_ms <= now_ms
            or tuple(e.ordinal for e in estimates) != tuple(b.ordinal for b in plan.batches)):
        raise ValueError("batch estimate scope")
    blockers: set[str] = set()
    cost = size = records = 0
    for batch, item in zip(plan.batches, estimates, strict=True):
        if any(e.observed_ms > claim.signed_ms for e in item.estimates):
            raise ValueError("future estimate in signed batch")
        result = review_budget(batch.acquisition, policy, item.estimates, now_ms)
        blockers.update(result.blockers)
        cost += result.total_microusd
        size += result.total_bytes
        records += sum(e.records for e in item.estimates)
    if plan.complete_signals != plan.total_signals:
        blockers.add("INCOMPLETE_FOUR_ROOT_COHORT")
    if cost > policy.budget_microusd:
        blockers.add("AGGREGATE_COST_CAP")
    if size > policy.max_billable_bytes:
        blockers.add("AGGREGATE_BYTE_CAP")
    values = (plan.report_sha256, pin, now_ms, cost, size, records, tuple(sorted(blockers)))
    return Budget(*values, stable_hash(("apex-batch-budget-v1", values)))
