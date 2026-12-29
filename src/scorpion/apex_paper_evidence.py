"""Independent offline paper-account execution evidence gate.

No paper venue integration, order send, account login or capital authority.
Signed, normalized receipts are declarations from configured reviewers;
signatures do not independently prove provider origin or broker semantics.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import TICK_CENTS, Contract, identifier, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class AccountRule:
    account_id: str
    venue: str
    environment: str
    as_of_ms: int
    expires_ms: int
    max_contracts: int
    max_loss_cents: int
    trailing_closed: bool
    rules_document_sha256: str

    def __post_init__(self) -> None:
        identifier(self.account_id)
        identifier(self.venue)
        if self.environment != "PAPER":
            raise ValueError("paper environment required")
        integer(self.as_of_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.as_of_ms+1, MAX_MS)
        integer(self.max_contracts, 1, 1000)
        integer(self.max_loss_cents, 1, 100_000_000)
        if type(self.trailing_closed) is not bool:
            raise ValueError("trailing flag")
        digest(self.rules_document_sha256)


@dataclass(frozen=True, slots=True)
class Intent:
    identity: str
    signal: str
    root: str
    symbol: str
    side: int
    quantity: int
    created_ms: int
    expires_ms: int
    reference_ticks: int

    def __post_init__(self) -> None:
        for value in (self.identity, self.signal, self.symbol):
            identifier(value)
        if self.root not in TICK_CENTS or not self.symbol.startswith(self.root):
            raise ValueError("intent root")
        # Reuse dated contract schema validation, not a continuous ticker.
        Contract(self.root, self.symbol, self.created_ms, self.expires_ms, 1)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("intent direction")
        integer(self.quantity, 1, 1000)
        integer(self.reference_ticks, 1, 10_000_000)


@dataclass(frozen=True, slots=True)
class PaperFill:
    fill_id: str
    order_id: str
    intent: str
    leg: str
    side: int
    quantity: int
    price_ticks: int
    fee_cents: int
    executed_ms: int
    received_ms: int

    def __post_init__(self) -> None:
        for value in (self.fill_id, self.order_id, self.intent):
            identifier(value)
        if (self.leg not in ("ENTRY", "EXIT") or type(self.side) is not int
                or self.side not in (-1, 1)):
            raise ValueError("fill side")
        integer(self.quantity, 1, 1000)
        integer(self.price_ticks, 1, 10_000_000)
        integer(self.fee_cents, 0, 100_000_000)
        integer(self.executed_ms, 1, MAX_MS)
        integer(self.received_ms, self.executed_ms, MAX_MS)


@dataclass(frozen=True, slots=True)
class Journal:
    campaign: str
    account_id: str
    venue: str
    environment: str
    seal_sha256: str
    strategy_evidence_sha256: str
    intent_sha256: str
    start_ms: int
    end_ms: int
    declared_fills: int
    opening_positions: int
    closing_positions: int
    opening_orders: int
    closing_orders: int
    broker_net_cents: int
    provider_export_sha256: str

    def __post_init__(self) -> None:
        for value in (self.campaign, self.account_id, self.venue):
            identifier(value)
        if self.environment != "PAPER":
            raise ValueError("paper journal required")
        for value in (self.seal_sha256, self.strategy_evidence_sha256, self.intent_sha256,
                      self.provider_export_sha256):
            digest(value)
        integer(self.start_ms, 1, MAX_MS-1)
        integer(self.end_ms, self.start_ms+1, MAX_MS)
        integer(self.declared_fills, 0, 100_000)
        for count in (self.opening_positions, self.closing_positions,
                      self.opening_orders, self.closing_orders):
            integer(count, 0, 100_000)
        integer(self.broker_net_cents, -10**15, 10**15)


@dataclass(frozen=True, slots=True)
class TradeAudit:
    intent: str
    status: str
    entered: int
    exited: int
    net_cents: int | None
    entry_slippage_cents: int | None
    max_receipt_latency_ms: int | None


@dataclass(frozen=True, slots=True)
class PaperQualification:
    journal_sha256: str
    seal_sha256: str
    strategy_evidence_sha256: str
    account_rule_sha256: str
    status: str
    rows: tuple[TradeAudit, ...]
    blockers: tuple[str, ...]
    reconciled_cents: int | None
    maximum_contracts: int
    worst_closed_drawdown_cents: int
    report_sha256: str
    authority: str = "PAPER_EVIDENCE_ONLY"
    verifies_intraday_marked_equity: bool = False
    verifies_actual_broker_connection: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def qualify_paper(journal: Journal, intents: tuple[Intent, ...], fills: tuple[PaperFill, ...],
                  observer_claim: Claim, observer: TrustKey, rule: AccountRule,
                  rule_claim: Claim, intent_claim: Claim, reviewer: TrustKey) -> PaperQualification:
    distinct_keys(observer, reviewer)
    if not 1 <= len(intents) <= 2000 or len(fills) > 100_000:
        raise ValueError("paper roster bound")
    rule_hash = stable_hash(rule)
    journal_hash = stable_hash((journal, fills))
    verify(rule_claim, reviewer, "apex-paper-account-rules", "ACCOUNT_REVIEWER", rule_hash)
    verify(observer_claim, observer, "apex-paper-execution-export", "PAPER_OBSERVER", journal_hash)
    intent_hash = stable_hash((journal.campaign, journal.account_id, journal.seal_sha256,
                               journal.strategy_evidence_sha256, intents))
    verify(intent_claim, reviewer, "apex-paper-intent-roster", "ACCOUNT_REVIEWER", intent_hash)
    if (journal.account_id != rule.account_id or journal.venue != rule.venue
            or journal.intent_sha256 != stable_hash(intents)
            or rule_claim.signed_ms > journal.start_ms or intent_claim.signed_ms > journal.start_ms
            or observer_claim.signed_ms < journal.end_ms
            or not rule.as_of_ms <= journal.start_ms < journal.end_ms <= rule.expires_ms):
        raise ValueError("paper scope, rules or observation chronology")
    roster = {i.identity: i for i in intents}
    if len(roster) != len(intents):
        raise ValueError("duplicate intents")
    blockers: set[str] = set()
    if any((journal.opening_positions, journal.closing_positions,
            journal.opening_orders, journal.closing_orders)):
        blockers.add("ACCOUNT_NOT_FLAT_OR_ORDERS_OPEN")
    if journal.declared_fills != len(fills):
        blockers.add("FILL_COUNT_MISMATCH")
    groups: dict[str, list[PaperFill]] = defaultdict(list)
    seen: set[str] = set()
    order_binding: dict[str, tuple[str, str]] = {}
    # Group by declared execution time and evaluate worst possible gross exposure within
    # a simultaneous batch (entries before exits). Never net opposite roots.
    events: dict[int, list[PaperFill]] = defaultdict(list)
    for f in fills:
        if f.fill_id in seen or f.intent not in roster:
            raise ValueError("duplicate fill or unbound intent")
        seen.add(f.fill_id)
        binding = (f.intent, f.leg)
        if order_binding.setdefault(f.order_id, binding) != binding:
            raise ValueError("order identity reused")
        i = roster[f.intent]
        if (not journal.start_ms <= i.created_ms < i.expires_ms <= journal.end_ms
                or not i.created_ms < f.executed_ms <= f.received_ms < journal.end_ms
                or f.executed_ms > i.expires_ms
                or f.side != (i.side if f.leg == "ENTRY" else -i.side)):
            raise ValueError("fill outside intent or account")
        groups[f.intent].append(f)
        events[f.executed_ms].append(f)
    rows: list[TradeAudit] = []
    closure: dict[int, list[int]] = defaultdict(list)
    all_net = 0
    for i in intents:
        if not journal.start_ms <= i.created_ms < i.expires_ms <= journal.end_ms:
            raise ValueError("intent outside campaign")
        quantities = [0, 0]
        cash = slip = 0
        complete = False
        last_entry = 0
        first_exit = MAX_MS
        values = sorted(groups[i.identity], key=lambda f: (f.executed_ms, f.fill_id))
        for f in values:
            entry = f.leg == "ENTRY"
            quantities[int(not entry)] += f.quantity
            tick_value = TICK_CENTS[i.root]
            cash -= f.side*f.quantity*f.price_ticks*tick_value+f.fee_cents
            if entry:
                last_entry = max(last_entry, f.executed_ms)
                slip += i.side*f.quantity*(f.price_ticks-i.reference_ticks)*tick_value
            else:
                first_exit = min(first_exit, f.executed_ms)
        entered, exited = quantities
        if entered > i.quantity or exited > entered or (exited and first_exit <= last_entry):
            blockers.add("ORDER_LIFECYCLE_CONFLICT")
            state = "CONFLICT"
        elif entered != i.quantity or exited != entered:
            blockers.add("INCOMPLETE_INTENT")
            state = "INCOMPLETE"
        else:
            complete = True
            state = "ROUND_TRIP_RECONCILED"
            all_net += cash
            closure[values[-1].executed_ms].append(cash)
        rows.append(TradeAudit(i.identity, state, entered, exited, cash if complete else None,
                               slip if entered else None,
                               max((f.received_ms-f.executed_ms for f in values), default=None)))
    active = maximum = 0
    for _, batch in sorted(events.items()):
        active += sum(f.quantity for f in batch if f.leg == "ENTRY")
        maximum = max(maximum, active)
        active -= sum(f.quantity for f in batch if f.leg == "EXIT")
        if active < 0:
            blockers.add("NEGATIVE_GROSS_POSITION")
    if active:
        blockers.add("NONZERO_GROSS_POSITION")
    if maximum > rule.max_contracts:
        blockers.add("CONTRACT_LIMIT_BREACH")
    equity = peak = worst = 0
    for _, batch_cash in sorted(closure.items()):
        # Same-clock closes: pessimistically realize losses before gains.
        equity += sum(min(0, p) for p in batch_cash)
        worst = max(worst, peak-equity)
        if equity <= (peak if rule.trailing_closed else 0)-rule.max_loss_cents:
            blockers.add("CLOSED_LOSS_BARRIER_BREACH")
        equity += sum(max(0, p) for p in batch_cash)
        peak = max(peak, equity)
    if all_net != journal.broker_net_cents:
        blockers.add("BROKER_NET_MISMATCH")
    status = "BLOCKED" if blockers else "DECLARED_PAPER_ROUND_TRIPS_RECONCILED"
    reconciled = all_net if all(r.net_cents is not None for r in rows) else None
    material = (journal_hash, journal.seal_sha256, journal.strategy_evidence_sha256,
                rule_hash, status, tuple(rows), tuple(sorted(blockers)),
                reconciled, maximum, worst)
    return PaperQualification(*material, stable_hash(("apex-paper-qualification-v1", material)))
