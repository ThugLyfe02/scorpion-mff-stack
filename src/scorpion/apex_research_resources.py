"""Observed task wall-clock profiles from independently retained checkpoints.

A descriptive research scheduling aid, not a compute cost model or SLA.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_agent_memory import EvidenceCampaign, memory, verify_chain
from .apex_attestation import TrustKey
from .apex_futures import integer
from .apex_research_agent import Campaign, Queue
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    minimum_distinct_inputs: int
    quantile_bps: int

    def __post_init__(self) -> None:
        integer(self.minimum_distinct_inputs, 2, 2048)
        integer(self.quantile_bps, 5000, 10000)


@dataclass(frozen=True, slots=True)
class Profile:
    mode: str
    attempts: int
    failed: int
    unresolved: int
    zero_or_missing_clock: int
    distinct_timed_inputs: int
    observed_upper_quantile_ms: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Candidate:
    task: str
    mode: str
    historical_elapsed_ms: int | None
    declared_uncertainty_per_ms: Rational | None
    rank: int | None


@dataclass(frozen=True, slots=True)
class Report:
    history_sha256: str
    campaign_sha256: str
    profiles: tuple[Profile, ...]
    candidates: tuple[Candidate, ...]
    report_sha256: str
    authority: str = "ADVISORY_RESOURCE_RESEARCH_ONLY"
    establishes_actual_compute_cost: bool = False
    establishes_future_runtime: bool = False
    changes_scheduling_policy: bool = False
    authorizes_orders: bool = False


def profile(c: Campaign, queue: Queue, history: tuple[EvidenceCampaign, ...],
            keys: dict[str, TrustKey], policy: Policy, now_ms: int) -> Report:
    graph = memory(history, keys, now_ms)
    if queue.campaign_sha256 != stable_hash(c):
        raise ValueError("resource campaign binding")
    # Exact repeated tasks are collapsed by mode/input using maximum observed
    # duration rather than treating repeats as independent observations.
    times: dict[str, dict[str, int]] = {}
    counts: dict[str, list[int]] = {}
    for b in history:
        a = verify_chain(b.campaign, b.seal, b.custodian, b.reviewer, b.observer,
                         keys, b.chain, now_ms)
        for task, o in zip(b.campaign.tasks, a.outcomes, strict=True):
            if o.state == "PENDING":
                continue
            counter = counts.setdefault(task.mode, [0, 0, 0, 0])
            counter[0] += 1
            if o.state == "FAILED":
                counter[1] += 1
            if o.state == "RESERVED":
                counter[2] += 1
            elif o.started_ms is None or o.completed_ms is None or o.completed_ms <= o.started_ms:
                counter[3] += 1
            else:
                d = times.setdefault(task.mode, {})
                elapsed = o.completed_ms-o.started_ms
                d[task.input_sha256] = max(elapsed, d.get(task.input_sha256, 0))
    profiles = []
    for mode in sorted(set(counts) | {t.mode for t in c.tasks}):
        attempts, failed, unresolved, zero = counts.get(mode, [0, 0, 0, 0])
        samples = sorted(times.get(mode, {}).values())
        blockers = []
        if len(samples) < policy.minimum_distinct_inputs:
            blockers.append("INSUFFICIENT_DISTINCT_TIMED_INPUTS")
        if unresolved:
            blockers.append("UNRESOLVED_RESERVATIONS")
        if zero:
            blockers.append("INCOMPLETE_CLOCK_RESOLUTION")
        if failed:
            blockers.append("FAILED_ATTEMPTS_PRESENT")
        quantile = (samples[(len(samples)*policy.quantile_bps+9999)//10000-1]
                    if samples else None)
        profiles.append(Profile(mode, attempts, failed, unresolved, zero, len(samples),
                                quantile, tuple(blockers)))
    lookup = {p.mode: p for p in profiles}
    states = {o.task: o.state for o in queue.outcomes}
    pending = []
    for task in c.tasks:
        if (now_ms >= c.expires_ms or states[task.identity] != "PENDING"
                or any(states[d] != "REVIEWED" for d in task.depends)
                or queue.attempts >= c.max_attempts
                or queue.consumed_units+task.work_units > c.max_units):
            continue
        p = lookup[task.mode]
        historic_ms = p.observed_upper_quantile_ms
        score = (Fraction(task.uncertainty_units, historic_ms)
                 if historic_ms and not p.blockers else None)
        pending.append((task, historic_ms, score))
    ranked = sorted(((t.identity, score) for t, _, score in pending if score is not None),
                    key=lambda x: (-x[1], x[0]))
    order = {identity: i for i, (identity, _) in enumerate(ranked, 1)}
    candidates = tuple(Candidate(t.identity, t.mode, elapsed,
                                 Rational.of(score) if score is not None else None,
                                 order.get(t.identity)) for t, elapsed, score in pending)
    values = (graph.report_sha256, stable_hash(c), tuple(profiles), candidates)
    return Report(*values, stable_hash(("apex-resource-profile-v1", policy, values)))
