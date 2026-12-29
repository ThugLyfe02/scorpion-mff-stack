"""Frozen prospective native replay of one repair challenger against one baseline."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_native_decision_audit import Capture, Model, Replay
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Arm:
    model: Model
    delay_ms: int
    horizon_ms: int

    def __post_init__(self) -> None:
        integer(self.delay_ms, 0, 60_000)
        integer(self.horizon_ms, 1, 86_400_000)


@dataclass(frozen=True, slots=True)
class Policy:
    proposal_sha256: str
    campaign_sha256s: tuple[str, ...]
    baseline: Arm
    challenger: Arm
    minimum_matched: int
    min_total_delta_cents: int
    max_fold_shortfall_cents: int
    max_drawdown_worsening_cents: int

    def __post_init__(self) -> None:
        digest(self.proposal_sha256)
        if (not 3 <= len(self.campaign_sha256s) <= 32
                or len(set(self.campaign_sha256s)) != len(self.campaign_sha256s)
                or self.baseline == self.challenger
                or self.baseline.model != self.challenger.model):
            raise ValueError("frozen forward challenger roster")
        for h in self.campaign_sha256s:
            digest(h)
        integer(self.minimum_matched, 1, 16384)
        integer(self.min_total_delta_cents, 1, 10**12)
        integer(self.max_fold_shortfall_cents, 0, 10**12)
        integer(self.max_drawdown_worsening_cents, 0, 10**12)


@dataclass(frozen=True, slots=True)
class Match:
    campaign_sha256: str
    intent: str
    signal: str
    baseline_cents: int | None
    challenger_cents: int | None
    baseline_worst_cents: int | None
    challenger_worst_cents: int | None
    baseline_status: str
    challenger_status: str


@dataclass(frozen=True, slots=True)
class Fold:
    campaign_sha256: str
    capture_sha256: str
    matched: int
    missing: int
    delta_cents: int
    max_drawdown_worsening_cents: int


@dataclass(frozen=True, slots=True)
class Report:
    policy_sha256: str
    proposal_sha256: str
    campaign_sha256s: tuple[str, ...]
    first_campaign_ms: int
    last_campaign_ms: int
    matches: tuple[Match, ...]
    folds: tuple[Fold, ...]
    matched: int
    missing: int
    delta_cents: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "PROSPECTIVE_MATCHED_NATIVE_REPLAY_ONLY"
    establishes_realized_improvement: bool = False
    authorizes_orders: bool = False


def evaluate(policy: Policy, seal: Claim, custodian: TrustKey,
             bundles: tuple[tuple[Campaign, Capture], ...], market: TrustKey,
             now_ms: int) -> Report:
    distinct_keys(custodian, market)
    pin = stable_hash(policy)
    verify(seal, custodian, "apex-forward-challenger-policy", "CUSTODIAN", pin)
    if (tuple(stable_hash(c) for c, _ in bundles) != policy.campaign_sha256s
            or seal.signed_ms >= bundles[0][0].starts_ms):
        raise ValueError("presealed challenger campaigns")
    signals: set[str] = set()
    exports: set[str] = set()
    folds: list[Fold] = []
    matches: list[Match] = []
    blockers = set()
    last = seal.signed_ms
    for c, capture in bundles:
        raw_ids = {s.original_export_sha256 for s in capture.segments}
        source_ids = {i.signal for i in c.intents}
        if (not last < c.starts_ms < c.expires_ms <= capture.claim.signed_ms <= now_ms
                or signals & source_ids or exports & raw_ids):
            raise ValueError("forward evidence chronology or reuse")
        signals.update(source_ids)
        exports.update(raw_ids)
        last = c.expires_ms
        baseline = Replay(c, policy.baseline.model, capture, market)
        challenger = Replay(c, policy.challenger.model, capture, market)
        matched = missing = delta = worsening = 0
        for i in c.intents:
            start_b = i.created_ms+policy.baseline.delay_ms
            start_c = i.created_ms+policy.challenger.delay_ms
            end_b = start_b+policy.baseline.horizon_ms
            end_c = start_c+policy.challenger.horizon_ms
            if (start_b >= i.expires_ms or start_c >= i.expires_ms
                    or max(end_b, end_c)*1_000_000+policy.baseline.model.native.max_decision_wait_ns
                    >= c.expires_ms*1_000_000):
                raise ValueError("challenger decision outside predeclared campaign")
            b = baseline.path(i, start_b, end_b)
            k = challenger.path(i, start_c, end_c)
            matches.append(Match(stable_hash(c), i.identity, i.signal, b.net_cents, k.net_cents,
                                 b.worst_observed_liquidation_cents,
                                 k.worst_observed_liquidation_cents, b.status, k.status))
            if (b.net_cents is None or k.net_cents is None
                    or b.worst_observed_liquidation_cents is None
                    or k.worst_observed_liquidation_cents is None):
                missing += 1
                continue
            matched += 1
            delta += k.net_cents-b.net_cents
            worsening = max(worsening, b.worst_observed_liquidation_cents
                            -k.worst_observed_liquidation_cents)
        if missing:
            blockers.add("FORWARD_UNMATCHED_PATH")
        if delta < -policy.max_fold_shortfall_cents:
            blockers.add("FORWARD_CAMPAIGN_UNDERPERFORMANCE")
        if worsening > policy.max_drawdown_worsening_cents:
            blockers.add("FORWARD_ADVERSE_MARK_WORSENING")
        folds.append(Fold(stable_hash(c), stable_hash(capture.claim), matched, missing,
                          delta, worsening))
    count = sum(f.matched for f in folds)
    missing_count = sum(f.missing for f in folds)
    total = sum(f.delta_cents for f in folds)
    if count < policy.minimum_matched or total < policy.min_total_delta_cents:
        blockers.add("FORWARD_EVIDENCE_FLOOR")
    fields = (pin, policy.proposal_sha256, policy.campaign_sha256s, bundles[0][0].starts_ms,
              bundles[-1][0].expires_ms, tuple(matches), tuple(folds), count, missing_count,
              total, tuple(sorted(blockers)))
    return Report(*fields, stable_hash(("apex-forward-challenger-v1", fields)))
