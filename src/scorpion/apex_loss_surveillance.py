"""Cohort-level loss concentration and sequential paper degradation diagnostics."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from math import comb

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_futures import integer
from .apex_loss_memory import Memory
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    account_policy_sha256: str
    strategy_sha256s: tuple[str, ...]
    adverse_campaign_cents: int
    null_adverse_bps: int
    alert_bps: int
    min_campaigns: int
    prior_alpha: int
    prior_beta: int
    max_failure_bps: int
    max_posterior_tail_bps: int

    def __post_init__(self) -> None:
        digest(self.account_policy_sha256)
        if (not 1 <= len(self.strategy_sha256s) <= 16
                or len(set(self.strategy_sha256s)) != len(self.strategy_sha256s)):
            raise ValueError("surveillance strategy roster")
        for h in self.strategy_sha256s:
            digest(h)
        integer(self.adverse_campaign_cents, 1, 10**12)
        integer(self.null_adverse_bps, 1, 9999)
        integer(self.alert_bps, 1, 1000)
        integer(self.min_campaigns, 2, 32)
        integer(self.prior_alpha, 1, 8)
        integer(self.prior_beta, 1, 8)
        integer(self.max_failure_bps, 1, 9999)
        integer(self.max_posterior_tail_bps, 1, 9999)


def beta_tail(alpha: int, beta: int, threshold_bps: int) -> Fraction:
    """Posterior P(p >= threshold) under the explicit IID Bernoulli model."""
    integer(alpha, 1, 40)
    integer(beta, 1, 40)
    integer(threshold_bps, 1, 9999)
    x = Fraction(threshold_bps, 10000)
    n = alpha+beta-1
    return sum((comb(n, j)*x**j*(1-x)**(n-j) for j in range(alpha)), Fraction(0))


def e_process(outcomes: tuple[bool, ...], null_bps: int) -> tuple[Fraction, Fraction]:
    """Mixture likelihood-ratio e-process under conditional adverse-rate null."""
    if len(outcomes) > 32:
        raise ValueError("campaign bound")
    p = Fraction(integer(null_bps, 1, 9999), 10000)
    alternatives = tuple(p+(1-p)*Fraction(k, 4) for k in (1, 2, 3))
    wealth = [Fraction(1) for _ in alternatives]
    peak = current = Fraction(1)
    for bad in outcomes:
        for j, q in enumerate(alternatives):
            wealth[j] *= q/p if bad else (1-q)/(1-p)
        current = sum(wealth, Fraction(0))/len(wealth)
        peak = max(peak, current)
    return current, peak


@dataclass(frozen=True, slots=True)
class Strategy:
    strategy_sha256: str
    campaign_count: int
    adverse_count: int
    net_cents: int
    gross_loss_cents: int
    e_value: Rational
    peak_e_value: Rational
    posterior_tail: Rational
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SharedLoss:
    left: str
    right: str
    common_regimes: tuple[str, ...]
    common_roots: tuple[str, ...]
    common_direction_regimes: tuple[tuple[str, int, str], ...]
    interpretation: str = "COHORT_OVERLAP_NOT_CAUSAL_DEPENDENCE"


@dataclass(frozen=True, slots=True)
class Report:
    policy_sha256: str
    memory_sha256: str
    strategies: tuple[Strategy, ...]
    shared_losses: tuple[SharedLoss, ...]
    report_sha256: str
    authority: str = "PAPER_SURVEILLANCE_RESEARCH_ONLY"
    establishes_iid_outcomes: bool = False
    establishes_conditional_null: bool = False
    authorizes_quarantine_release: bool = False
    authorizes_orders: bool = False


def _ratio(x: Fraction) -> Rational:
    return Rational(x.numerator, x.denominator)


def evaluate(policy: Policy, seal: Claim, custodian: TrustKey, memory: Memory,
             campaign_strategies: tuple[str, ...]) -> Report:
    """Caller must verify each campaign hash against the signed archive roster."""
    pin = stable_hash(policy)
    verify(seal, custodian, "apex-loss-surveillance-policy", "CUSTODIAN", pin)
    if (not memory.records or seal.signed_ms >= memory.records[0].starts_ms
            or memory.policy_sha256 != policy.account_policy_sha256
            or len(campaign_strategies) != len(memory.records)
            or any(x not in policy.strategy_sha256s for x in campaign_strategies)):
        raise ValueError("surveillance roster")
    stats = []
    loss_groups: dict[str, set[tuple[str, int, str]]] = {}
    for strategy in policy.strategy_sha256s:
        outcomes = []
        net = gross = 0
        groups: set[tuple[str, int, str]] = set()
        for record, owner in zip(memory.records, campaign_strategies, strict=True):
            if owner != strategy:
                continue
            if any(r.strategy_sha256 != owner for r in record.rows):
                raise ValueError("surveillance campaign strategy mismatch")
            gain = sum(r.episode.net_cents for r in record.rows)
            loss = -sum(min(0, r.episode.net_cents) for r in record.rows)
            net += gain
            gross += loss
            outcomes.append(gain <= -policy.adverse_campaign_cents)
            groups.update((r.episode.root, r.side, r.regime) for r in record.rows
                          if r.episode.net_cents < 0 and r.regime != "UNKNOWN")
        count, bad = len(outcomes), sum(outcomes)
        e, peak = e_process(tuple(outcomes), policy.null_adverse_bps)
        posterior = beta_tail(policy.prior_alpha+bad, policy.prior_beta+count-bad,
                              policy.max_failure_bps)
        findings = []
        if count < policy.min_campaigns:
            findings.append("INSUFFICIENT_CAMPAIGNS")
        # Bonferroni allocation across presealed strategies; retain max wealth
        # so subsequent wins cannot silently erase an earlier alert.
        if peak*policy.alert_bps >= 10000*len(policy.strategy_sha256s):
            findings.append("CONDITIONAL_SEQUENTIAL_DEGRADATION_ALERT")
        if posterior*10000 > policy.max_posterior_tail_bps:
            findings.append("BAYESIAN_ADVERSE_RATE_CONCERN")
        if strategy in memory.quarantined_strategies:
            findings.append("ARCHIVED_STRATEGY_QUARANTINE")
        stats.append(Strategy(strategy, count, bad, net, gross, _ratio(e), _ratio(peak),
                              _ratio(posterior), tuple(sorted(findings))))
        loss_groups[strategy] = groups
    shared = []
    for left, right in combinations(policy.strategy_sha256s, 2):
        a, b = loss_groups[left], loss_groups[right]
        common = tuple(sorted(a & b))
        roots = tuple(sorted({x[0] for x in a} & {x[0] for x in b}))
        regimes = tuple(sorted({x[2] for x in a} & {x[2] for x in b}))
        if roots or regimes:
            shared.append(SharedLoss(left, right, regimes, roots, common))
    fields = (pin, memory.report_sha256, tuple(stats), tuple(shared))
    return Report(*fields, stable_hash(("apex-loss-surveillance-v1", fields)))
