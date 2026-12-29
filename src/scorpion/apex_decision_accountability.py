"""Retrospective accounting of paper-review decisions, including abstentions.

Signed declared outcomes are not venue fills or independently verified prices.
The metrics describe bounded hypothetical outcomes, never predictive edge,
causal performance, trade authorization or a strategy promotion.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_entry_verdict import Verdict
from .apex_futures import identifier, integer
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash

READY = "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW"
ABSTAIN = "ABSTAIN"


@dataclass(frozen=True, slots=True)
class Protocol:
    campaign_sha256: str
    model_sha256: str
    horizon_ms: int
    clip_cents: int
    deadline_ms: int

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        digest(self.model_sha256)
        integer(self.horizon_ms, 1, 86_400_000)
        integer(self.clip_cents, 1, 10**9)
        integer(self.deadline_ms, 1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Decision:
    intent: str
    verdict: Verdict
    claim: Claim


@dataclass(frozen=True, slots=True)
class Outcome:
    intent: str
    intent_sha256: str
    model_sha256: str
    start_ms: int
    end_ms: int
    evidence_sha256: str
    net_cents: int | None

    def __post_init__(self) -> None:
        identifier(self.intent)
        for value in (self.intent_sha256, self.model_sha256, self.evidence_sha256):
            digest(value)
        integer(self.start_ms, 1, MAX_MS-1)
        integer(self.end_ms, self.start_ms+1, MAX_MS)
        if self.net_cents is not None:
            integer(self.net_cents, -10**12, 10**12)


@dataclass(frozen=True, slots=True)
class Row:
    intent: str
    disposition: str
    blockers: tuple[str, ...]
    verdict_sha256: str | None
    outcome_sha256: str | None
    clipped_net_cents: int | None


@dataclass(frozen=True, slots=True)
class Bucket:
    disposition: str
    count: int
    observed: int
    clipped_net_cents: int
    lower_cents: int
    upper_cents: int


@dataclass(frozen=True, slots=True)
class Report:
    protocol_sha256: str
    rows: tuple[Row, ...]
    buckets: tuple[Bucket, ...]
    reason_counts: tuple[tuple[str, int], ...]
    omitted_decisions: int
    unresolved_outcomes: int
    report_sha256: str
    authority: str = "RETROSPECTIVE_RESEARCH_ONLY"
    proves_profitability: bool = False
    verifies_outcomes: bool = False
    authorizes_orders: bool = False


def _validate_verdict(v: Verdict) -> None:
    values = (v.campaign_sha256, v.intent_sha256, v.audit_sha256, v.comparison_sha256,
              v.risk_sha256, v.evidence_sha256, v.evaluated_ms, v.expires_ms,
              v.spread_ticks, v.displayed_entry_depth, v.adverse_reference_ticks,
              v.immediate_cross_and_fee_cents, v.blockers, v.disposition)
    if (v.report_sha256 != stable_hash(("apex-entry-verdict-v1", values))
            or v.authority != "PAPER_ENTRY_HUMAN_REVIEW_ONLY"
            or any(flag is not False for flag in (
                v.verifies_provider_authentication, v.establishes_expected_profit,
                v.reserves_exposure, v.authorizes_orders, v.authorizes_live_activation))
            or v.disposition != (ABSTAIN if v.blockers else READY)
            or tuple(sorted(set(v.blockers))) != v.blockers):
        raise ValueError("invalid verdict")
    for h in (v.campaign_sha256, v.intent_sha256, v.audit_sha256,
              v.comparison_sha256, v.risk_sha256, v.evidence_sha256):
        digest(h)
    for n in (v.evaluated_ms, v.expires_ms):
        integer(n, 1, MAX_MS)
    for n in (v.spread_ticks, v.displayed_entry_depth, v.adverse_reference_ticks,
              v.immediate_cross_and_fee_cents):
        integer(n, 0, 10**12)


def account(campaign: Campaign, protocol: Protocol, seal: Claim, custodian: TrustKey,
            decisions: tuple[Decision, ...], reviewer: TrustKey,
            outcomes: tuple[tuple[Outcome, Claim], ...], observer: TrustKey,
            now_ms: int) -> Report:
    integer(now_ms, 1, MAX_MS)
    distinct_keys(custodian, reviewer, observer)
    pin = stable_hash(campaign)
    protocol_pin = stable_hash(protocol)
    if (protocol.campaign_sha256 != pin or seal.signed_ms >= campaign.starts_ms
            or not campaign.expires_ms+protocol.horizon_ms <= protocol.deadline_ms <= now_ms):
        raise ValueError("protocol chronology/scope")
    verify(seal, custodian, "apex-accountability-protocol", "CUSTODIAN", protocol_pin)
    intents = {i.identity: i for i in campaign.intents}
    if max(len(decisions), len(outcomes)) > len(intents):
        raise ValueError("evidence roster bound")
    ds = {d.intent: d for d in decisions}
    os = {o.intent: (o, proof) for o, proof in outcomes}
    if (len(ds) != len(decisions) or len(os) != len(outcomes)
            or not ds.keys() <= intents.keys() or not os.keys() <= intents.keys()):
        raise ValueError("duplicate or out-of-roster evidence")
    contracts = {c.symbol: c for c in campaign.contracts}
    rows: list[Row] = []
    reasons: dict[str, int] = {}
    for i in sorted(campaign.intents, key=lambda x: (x.created_ms, x.identity)):
        d = ds.get(i.identity)
        pair = os.get(i.identity)
        disposition = "MISSING_DECISION"
        blockers: tuple[str, ...] = ()
        verdict_hash = None
        # Fixed start for missing decisions prevents favorable timestamp selection.
        start = i.expires_ms
        if d:
            v = d.verdict
            _validate_verdict(v)
            if (v.campaign_sha256 != pin or v.intent_sha256 != stable_hash(i)
                    or not i.created_ms <= v.evaluated_ms <= d.claim.signed_ms < i.expires_ms
                    or (v.disposition == READY and d.claim.signed_ms >= v.expires_ms)):
                raise ValueError("decision scope/chronology")
            verify(d.claim, reviewer, "apex-accountability-decision", "ACCOUNT_REVIEWER",
                   stable_hash((protocol_pin, i.identity, v)))
            disposition, blockers, verdict_hash, start = (
                v.disposition, v.blockers, v.report_sha256, d.claim.signed_ms)
        for b in blockers:
            reasons[b] = reasons.get(b, 0)+1
        outcome_hash = None
        clipped = None
        if pair:
            o, proof = pair
            if (o.intent_sha256 != stable_hash(i) or o.model_sha256 != protocol.model_sha256
                    or o.start_ms != start or o.end_ms != start+protocol.horizon_ms
                    or not o.end_ms <= proof.signed_ms <= protocol.deadline_ms
                    or (o.net_cents is not None and
                        o.end_ms >= contracts[i.symbol].end_ms)):
                raise ValueError("outcome scope/chronology")
            verify(proof, observer, "apex-accountability-outcome", "MARKET_DATA_REVIEWER",
                   stable_hash((protocol_pin, o)))
            outcome_hash = stable_hash(o)
            if o.net_cents is not None:
                clipped = max(-protocol.clip_cents, min(protocol.clip_cents, o.net_cents))
        rows.append(Row(i.identity, disposition, blockers, verdict_hash, outcome_hash, clipped))
    buckets = []
    for label in (READY, ABSTAIN, "MISSING_DECISION"):
        members = [r for r in rows if r.disposition == label]
        known = [r.clipped_net_cents for r in members if r.clipped_net_cents is not None]
        total = sum(known)
        width = (len(members)-len(known))*protocol.clip_cents
        buckets.append(Bucket(label, len(members), len(known), total, total-width, total+width))
    values = (protocol_pin, tuple(rows), tuple(buckets), tuple(sorted(reasons.items())),
              sum(r.disposition == "MISSING_DECISION" for r in rows),
              sum(r.clipped_net_cents is None for r in rows))
    return Report(*values, stable_hash(("apex-decision-accountability-v1", values)))
