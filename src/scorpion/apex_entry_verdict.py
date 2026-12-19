"""Conservative single-entry PAPER review, never execution authority."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import ROOTS, TICK_CENTS, Quote, Signal, identifier, integer
from .apex_paper_lifecycle import Audit, Campaign
from .apex_portfolio_guard import (
    AccountLimit,
    AccountState,
    Exposure,
    GuardPolicy,
    Shock,
    assess,
)
from .apex_provider_reconcile import Snapshot, compare
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    max_signal_age_ms: int
    max_source_review_age_ms: int
    max_quote_age_ms: int
    max_snapshot_age_ms: int
    max_spread_ticks: int
    max_adverse_ticks: int
    max_immediate_cost_cents: int

    def __post_init__(self) -> None:
        for v in (self.max_signal_age_ms, self.max_source_review_age_ms,
                  self.max_quote_age_ms, self.max_snapshot_age_ms):
            integer(v, 1, 60_000)
        integer(self.max_spread_ticks, 1, 1000)
        integer(self.max_adverse_ticks, 0, 10000)
        integer(self.max_immediate_cost_cents, 1, 10**10)


@dataclass(frozen=True, slots=True)
class Source:
    signal: Signal
    revision_sha256: str
    observed_ms: int
    state: str

    def __post_init__(self) -> None:
        digest(self.revision_sha256)
        integer(self.observed_ms, self.signal.received_ms, MAX_MS)
        if self.state not in ("ACTIVE", "REVOKED", "AMBIGUOUS"):
            raise ValueError("source state")


@dataclass(frozen=True, slots=True)
class Qualification:
    strategy_sha256: str
    seal_sha256: str
    evidence_sha256: str
    expires_ms: int
    status: str

    def __post_init__(self) -> None:
        for v in (self.strategy_sha256, self.seal_sha256, self.evidence_sha256):
            digest(v)
        integer(self.expires_ms, 1, MAX_MS)
        if self.status not in ("PAPER_REVIEW_QUALIFIED", "BLOCKED"):
            raise ValueError("qualification status")


@dataclass(frozen=True, slots=True)
class Portfolio:
    limit: AccountLimit
    state: AccountState
    actual: tuple[Exposure, ...]
    proposed: Exposure
    shocks: tuple[Shock, ...]
    policy: GuardPolicy


@dataclass(frozen=True, slots=True)
class Evidence:
    policy_claim: Claim
    qualification_claim: Claim
    source_claim: Claim
    quote_claim: Claim
    snapshot_claim: Claim
    audit_claim: Claim
    rule_claim: Claim
    state_claim: Claim
    proposal_claim: Claim


@dataclass(frozen=True, slots=True)
class Verdict:
    campaign_sha256: str
    intent_sha256: str
    audit_sha256: str
    comparison_sha256: str
    risk_sha256: str
    evidence_sha256: str
    evaluated_ms: int
    expires_ms: int
    spread_ticks: int
    displayed_entry_depth: int
    adverse_reference_ticks: int
    immediate_cross_and_fee_cents: int
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "PAPER_ENTRY_HUMAN_REVIEW_ONLY"
    verifies_provider_authentication: bool = False
    establishes_expected_profit: bool = False
    reserves_exposure: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def review(c: Campaign, intent_id: str, audit: Audit, snapshot: Snapshot,
           source: Source, quote: Quote, qualification: Qualification, portfolio: Portfolio,
           policy: Policy, evidence: Evidence, keys: dict[str, TrustKey], now_ms: int) -> Verdict:
    integer(now_ms, 1, MAX_MS)
    identifier(intent_id)
    intent = next((i for i in c.intents if i.identity == intent_id), None)
    if intent is None:
        raise ValueError("sealed intent required")
    sig = source.signal
    pin = stable_hash(c)
    if (sig.identity != intent.signal or sig.side != intent.side
            or intent.root not in ROOTS[sig.underlying] or quote.symbol != intent.symbol
            or qualification.strategy_sha256 != c.strategy_sha256
            or qualification.seal_sha256 != c.seal_sha256):
        raise ValueError("intent/source/strategy binding")
    cu = keys[evidence.policy_claim.key_id]
    research = keys[evidence.qualification_claim.key_id]
    src = keys[evidence.source_claim.key_id]
    market = keys[evidence.quote_claim.key_id]
    observer = keys[evidence.snapshot_claim.key_id]
    account = keys[evidence.audit_claim.key_id]
    distinct_keys(cu, research, src, market, observer, account)
    verify(evidence.policy_claim, cu, "apex-entry-policy", "CUSTODIAN",
           stable_hash((c.strategy_sha256, policy)))
    verify(evidence.qualification_claim, research, "apex-entry-qualification", "RESEARCHER",
           stable_hash(qualification))
    verify(evidence.source_claim, src, "apex-entry-source", "SOURCE_OBSERVER",
           stable_hash((pin, intent, source)))
    verify(evidence.quote_claim, market, "apex-entry-quote", "MARKET_DATA_REVIEWER",
           stable_hash((pin, intent, quote)))
    if (not evidence.policy_claim.signed_ms < sig.received_ms
            or not evidence.qualification_claim.signed_ms < sig.received_ms
            or not sig.received_ms <= intent.created_ms
            or not source.observed_ms <= evidence.source_claim.signed_ms <= now_ms
            or not quote.received_ms <= evidence.quote_claim.signed_ms <= now_ms
            or evidence.rule_claim.key_id != account.key_id
            or evidence.state_claim.key_id != observer.key_id
            or evidence.proposal_claim.key_id != research.key_id):
        raise ValueError("entry chronology or key scope")
    comparison = compare(c, audit, snapshot, evidence.snapshot_claim, observer,
                         evidence.audit_claim, account, now_ms, policy.max_snapshot_age_ms)
    limit, state, proposal = portfolio.limit, portfolio.state, portfolio.proposed
    if ((limit.account, limit.provider, limit.environment) != (c.account, c.venue, "PAPER")
            or state.account != c.account or state.observed_ms != snapshot.observed_ms
            or state.export_sha256 != snapshot.export_sha256
            or (proposal.identity, proposal.account, proposal.symbol, proposal.root,
                proposal.side, proposal.quantity, proposal.state)
            != (intent.identity, c.account, intent.symbol, intent.root,
                intent.side, intent.quantity, "PROPOSED")):
        raise ValueError("risk scope does not match exact intent and snapshot")
    registry = {x.symbol: x for x in c.contracts}
    expected = sorted([(p.symbol, 1 if p.signed_quantity > 0 else -1,
                        abs(p.signed_quantity), "POSITION") for p in snapshot.positions]
                      + [(o.symbol, o.side, o.remaining, "WORKING") for o in snapshot.working])
    actual = sorted((p.symbol, p.side, p.quantity, p.state) for p in portfolio.actual)
    if expected != actual or any(p.account != c.account for p in portfolio.actual):
        raise ValueError("risk exposures do not reconstruct snapshot")
    risk = assess((limit,), (state,), portfolio.actual, (proposal,), c.contracts,
                  portfolio.shocks, portfolio.policy, evidence.rule_claim, account,
                  evidence.state_claim, observer, evidence.proposal_claim, research, now_ms)
    blockers = set(comparison.blockers) | set(risk.blockers)
    if comparison.status != "DECLARED_SNAPSHOT_RECONCILED":
        blockers.add("RECONCILIATION_BLOCKED")
    if risk.status != "PAPER_RISK_DOSSIER_READY_FOR_HUMAN_REVIEW":
        blockers.add("RISK_BLOCKED")
    if source.state != "ACTIVE":
        blockers.add("SOURCE_NOT_ACTIVE")
    if sig.kind != "DIRECTIONAL":
        blockers.add("NON_DIRECTIONAL_SOURCE")
    if qualification.status != "PAPER_REVIEW_QUALIFIED":
        blockers.add("STRATEGY_QUALIFICATION_BLOCKED")
    if not c.starts_ms <= now_ms < min(c.expires_ms, intent.expires_ms, qualification.expires_ms):
        blockers.add("INTENT_OR_QUALIFICATION_EXPIRED")
    if now_ms < intent.created_ms or now_ms-sig.received_ms > policy.max_signal_age_ms:
        blockers.add("SIGNAL_NOT_CURRENT")
    if now_ms-source.observed_ms > policy.max_source_review_age_ms:
        blockers.add("STALE_SOURCE_REVIEW")
    if (not sig.received_ms <= quote.received_ms < now_ms
            or now_ms-quote.event_ms > policy.max_quote_age_ms):
        blockers.add("QUOTE_NOT_CURRENT")
    if any(o.leg == "ENTRY" and next(i for i in c.intents if i.identity == o.intent).signal
           == sig.identity for o in audit.orders):
        blockers.add("SIGNAL_ALREADY_ATTEMPTED")
    qty_micro = intent.quantity*(1 if intent.root.startswith("M") else 10)
    if audit.open_micro+audit.reserved_entry_micro+qty_micro > c.max_gross_micro:
        blockers.add("CAMPAIGN_GROSS_CAP")
    spread = quote.ask-quote.bid
    depth = quote.ask_size if intent.side == 1 else quote.bid_size
    opposite_depth = quote.bid_size if intent.side == 1 else quote.ask_size
    price = quote.ask if intent.side == 1 else quote.bid
    adverse = max(0, intent.side*(price-intent.reference_ticks))
    cross = intent.quantity*(spread*TICK_CENTS[intent.root]+2*registry[intent.symbol].fee_cents)
    if spread > policy.max_spread_ticks:
        blockers.add("SPREAD_LIMIT")
    if min(depth, opposite_depth) < intent.quantity:
        blockers.add("DISPLAYED_DEPTH_SHORTFALL")
    if adverse > policy.max_adverse_ticks:
        blockers.add("REFERENCE_DISPLACEMENT_LIMIT")
    if cross > policy.max_immediate_cost_cents:
        blockers.add("CROSS_AND_FEE_LIMIT")
    expires = min(intent.expires_ms, c.expires_ms, qualification.expires_ms, limit.expires_ms,
                  sig.received_ms+policy.max_signal_age_ms+1,
                  source.observed_ms+policy.max_source_review_age_ms+1,
                  quote.event_ms+policy.max_quote_age_ms+1,
                  snapshot.observed_ms+min(policy.max_snapshot_age_ms,
                                           portfolio.policy.max_age_ms)+1)
    values = (pin, stable_hash(intent), audit.report_sha256, comparison.report_sha256,
              risk.report_sha256, stable_hash((source, quote, qualification, portfolio,
                                                policy, evidence)), now_ms, expires,
              spread, depth, adverse, cross, tuple(sorted(blockers)),
              "ABSTAIN" if blockers else "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
    return Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))
