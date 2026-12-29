"""Offline, presealed veto-policy learning from recorded paper losses.

The replay selectively omits recorded baseline episodes. It is not a
counterfactual execution simulation or an autonomous strategy mutation.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_futures import TICK_CENTS, identifier, integer
from .apex_loss_memory import REGIMES, Memory, Record, Row
from .provenance import stable_hash


@dataclass(frozen=True, slots=True, order=True)
class Cohort:
    strategy_sha256: str
    root: str
    side: int
    regime: str

    def __post_init__(self) -> None:
        digest(self.strategy_sha256)
        if (self.root not in TICK_CENTS or type(self.side) is not int
                or self.side not in (-1, 1) or self.regime not in REGIMES):
            raise ValueError("loss cohort")


@dataclass(frozen=True, slots=True)
class Rule:
    identity: str
    cohort: Cohort
    loss_count: int
    lookback_ms: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        integer(self.loss_count, 1, 32)
        integer(self.lookback_ms, 1, 7*86_400_000)
        if self.cohort.regime == "UNKNOWN":
            raise ValueError("unknown regime cannot define a repair")


@dataclass(frozen=True, slots=True)
class Policy:
    account_policy_sha256: str
    train_campaigns: int
    total_campaigns: int
    candidates: tuple[Rule, ...]
    minimum_suppressed: int
    minimum_retained: int
    minimum_delta_cents: int
    max_suppressed_bps: int

    def __post_init__(self) -> None:
        digest(self.account_policy_sha256)
        integer(self.total_campaigns, 4, 32)
        integer(self.train_campaigns, 2, self.total_campaigns-2)
        if (not 1 <= len(self.candidates) <= 32
                or len({r.identity for r in self.candidates}) != len(self.candidates)):
            raise ValueError("sealed repair family")
        integer(self.minimum_suppressed, 1, 4096)
        integer(self.minimum_retained, 1, 4096)
        integer(self.minimum_delta_cents, 1, 10**12)
        integer(self.max_suppressed_bps, 1, 9999)


@dataclass(frozen=True, slots=True)
class CohortStats:
    cohort: Cohort
    episodes: int
    losses: int
    observed_gross_loss_cents: int
    observed_net_cents: int


@dataclass(frozen=True, slots=True)
class Fold:
    campaign_sha256: str
    baseline_cents: int
    retained_cents: int
    retained: int
    suppressed: int
    suppressed_losses: int
    suppressed_gains: int
    delta_cents: int


@dataclass(frozen=True, slots=True)
class Evaluation:
    rule: str
    folds: tuple[Fold, ...]
    retained: int
    suppressed: int
    delta_cents: int
    minimum_fold_delta_cents: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Proposal:
    policy_sha256: str
    memory_sha256: str
    cohorts: tuple[CohortStats, ...]
    training: tuple[Evaluation, ...]
    selected: str | None
    holdout: Evaluation | None
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "OFFLINE_REPAIR_PROPOSAL_ONLY"
    establishes_causal_improvement: bool = False
    authorizes_strategy_mutation: bool = False
    authorizes_orders: bool = False


def _cohort(row: Row) -> Cohort:
    return Cohort(row.strategy_sha256, row.episode.root, row.side, row.regime)


def _evaluate(rule: Rule, records: tuple[Record, ...], p: Policy) -> Evaluation:
    folds = []
    for record in records:
        # All baseline observations remain available in shadow replay,
        # even when the candidate would have suppressed an earlier trade.
        # Strict close-before-decision prevents hindsight and timestamp ties.
        closed = sorted((r for r in record.rows if _cohort(r) == rule.cohort
                         and r.episode.net_cents < 0), key=lambda r: r.episode.closed_observed_ms)
        retained = suppressed = suppressed_losses = suppressed_gains = 0
        baseline = net = 0
        left = right = 0
        for row in sorted(record.rows, key=lambda r: (r.decision_ms, r.episode.first_fill_id)):
            pnl = row.episode.net_cents
            baseline += pnl
            while right < len(closed) and closed[right].episode.closed_observed_ms < row.decision_ms:
                right += 1
            while left < right and closed[left].episode.closed_observed_ms < (
                row.decision_ms-rule.lookback_ms
            ):
                left += 1
            if _cohort(row) == rule.cohort and right-left >= rule.loss_count:
                suppressed += 1
                suppressed_losses += pnl < 0
                suppressed_gains += pnl > 0
            else:
                retained += 1
                net += pnl
        folds.append(Fold(record.campaign_sha256, baseline, net, retained, suppressed,
                          suppressed_losses, suppressed_gains, net-baseline))
    retained_count = sum(f.retained for f in folds)
    blocked_count = sum(f.suppressed for f in folds)
    delta = sum(f.delta_cents for f in folds)
    minimum = min(f.delta_cents for f in folds)
    blockers = []
    if retained_count < p.minimum_retained or blocked_count < p.minimum_suppressed:
        blockers.append("INSUFFICIENT_RETAINED_OR_SUPPRESSED")
    if blocked_count*10000 > (retained_count+blocked_count)*p.max_suppressed_bps:
        blockers.append("SUPPRESSION_COVERAGE_LIMIT")
    if delta < p.minimum_delta_cents:
        blockers.append("OBSERVED_DELTA_FLOOR")
    if minimum < 0:
        blockers.append("NEGATIVE_CAMPAIGN_DELTA")
    return Evaluation(rule.identity, tuple(folds), retained_count, blocked_count, delta,
                      minimum, tuple(sorted(blockers)))


def propose(p: Policy, seal: Claim, custodian: TrustKey, memory: Memory) -> Proposal:
    pin = stable_hash(p)
    verify(seal, custodian, "apex-loss-repair-policy", "CUSTODIAN", pin)
    if (memory.policy_sha256 != p.account_policy_sha256
            or len(memory.records) != p.total_campaigns
            or seal.signed_ms >= memory.records[0].starts_ms):
        raise ValueError("presealed complete TRAIN/HOLDOUT prefix required")
    groups: dict[Cohort, list[Row]] = {}
    for r in memory.records:
        for row in r.rows:
            groups.setdefault(_cohort(row), []).append(row)
    cohorts = tuple(CohortStats(k, len(rs), sum(r.episode.net_cents < 0 for r in rs),
                                -sum(min(0, r.episode.net_cents) for r in rs),
                                sum(r.episode.net_cents for r in rs))
                    for k, rs in sorted(groups.items()))
    train = memory.records[:p.train_campaigns]
    hold = memory.records[p.train_campaigns:]
    training = tuple(_evaluate(rule, train, p) for rule in p.candidates)
    eligible = [r for r in training if not r.blockers]
    winner = min(eligible, key=lambda x: (-x.delta_cents, x.suppressed, x.rule)) if eligible else None
    holdout = None
    blockers = set()
    if winner is None:
        blockers.add("NO_TRAIN_REPAIR_ELIGIBLE")
    else:
        rule = next(r for r in p.candidates if r.identity == winner.rule)
        holdout = _evaluate(rule, hold, p)
        blockers.update(holdout.blockers)
        if any(r.episode.net_cents < 0 and r.regime == "UNKNOWN"
               and r.strategy_sha256 == rule.cohort.strategy_sha256
               for record in memory.records for r in record.rows):
            blockers.add("STRATEGY_LOSS_CONTEXT_UNKNOWN")
    fields = (pin, memory.report_sha256, cohorts, training, winner.rule if winner else None,
              holdout, tuple(sorted(blockers)),
              "REPAIR_REJECTED" if blockers else "REPAIR_CANDIDATE_FOR_INDEPENDENT_RESEARCH_REVIEW")
    return Proposal(*fields, stable_hash(("apex-loss-learning-proposal-v1", fields)))


@dataclass(frozen=True, slots=True)
class Review:
    proposal_sha256: str
    evidence_sha256: str
    disposition: str

    def __post_init__(self) -> None:
        digest(self.proposal_sha256)
        digest(self.evidence_sha256)
        if self.disposition not in ("REJECTED", "RETAIN_FOR_FURTHER_RESEARCH"):
            raise ValueError("no promotion or automatic activation")


def review(proposal: Proposal, recommendation: Review, claim: Claim,
           reviewer: TrustKey) -> str:
    if (recommendation.proposal_sha256 != proposal.report_sha256
            or (recommendation.disposition == "RETAIN_FOR_FURTHER_RESEARCH"
                and proposal.blockers)):
        raise ValueError("invalid repair review")
    verify(claim, reviewer, "apex-loss-repair-review", "RESEARCHER", stable_hash(recommendation))
    return stable_hash((proposal.report_sha256, recommendation, claim))
