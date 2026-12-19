"""Exact realized-loss accounting against independently admitted native quotes.

The decomposition is an identity, not causal attribution. A quote is not a
guaranteed fill. Missing observations stay unknown rather than becoming zero.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_futures import TICK_CENTS, integer
from .apex_native import NS
from .apex_native_decision_audit import Capture, Model, Replay
from .apex_outcome_accountability import Report as Outcomes
from .apex_paper_lifecycle import Audit, Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    campaign_sha256: str
    model_sha256: str
    max_benchmark_age_ns: int
    material_gap_cents: int

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        digest(self.model_sha256)
        integer(self.max_benchmark_age_ns, 1, 60*NS)
        integer(self.material_gap_cents, 1, 10**12)


@dataclass(frozen=True, slots=True)
class FillBenchmark:
    fill_id: str
    intent: str
    quote_clock_ns: int | None
    bid_ticks: int | None
    ask_ticks: int | None
    actual_cash_twice_cents: int
    fees_twice_cents: int
    midpoint_cash_twice_cents: int | None
    touch_cash_twice_cents: int | None
    disposition: str


@dataclass(frozen=True, slots=True)
class Attribution:
    intent: str
    root: str
    actual_net_twice_cents: int | None
    modeled_net_twice_cents: int | None
    fees_twice_cents: int
    midpoint_net_twice_cents: int | None
    spread_cost_twice_cents: int | None
    fill_shortfall_twice_cents: int | None
    midpoint_timing_gap_twice_cents: int | None
    model_friction_twice_cents: int | None
    actual_minus_model_twice_cents: int | None
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    campaign_sha256: str
    audit_sha256: str
    outcomes_sha256: str
    policy_sha256: str
    admission_sha256: str
    fills: tuple[FillBenchmark, ...]
    rows: tuple[Attribution, ...]
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "RECONCILED_LOSS_ACCOUNTING_RESEARCH_ONLY"
    establishes_causal_attribution: bool = False
    authorizes_orders: bool = False


def evaluate(c: Campaign, a: Audit, outcomes: Outcomes, policy: Policy, seal: Claim,
             custodian: TrustKey, model: Model, capture: Capture, market: TrustKey) -> Report:
    pin = stable_hash(c)
    verify(seal, custodian, "apex-loss-attribution-policy", "CUSTODIAN", stable_hash(policy))
    outcome_fields = (outcomes.protocol_sha256, outcomes.policy_sha256,
                      outcomes.accountability_sha256, outcomes.comparison_sha256,
                      outcomes.admission_sha256, outcomes.rows, outcomes.cohorts,
                      outcomes.comparison_blockers, outcomes.findings)
    audit_fields = (a.campaign_sha256, a.sequence, a.head_sha256, a.orders, a.fills, a.frames,
                    a.open_micro, a.reserved_entry_micro, a.peak_reserved_micro,
                    a.frozen, a.status, a.checkpoint_verified)
    im = {i.identity: i for i in c.intents}
    if (policy.campaign_sha256 != pin or policy.model_sha256 != model.pin
            or seal.signed_ms >= c.starts_ms or a.campaign_sha256 != pin
            or a.report_sha256 != stable_hash(("apex-paper-audit-v1", audit_fields))
            or outcomes.report_sha256 != stable_hash(("apex-outcome-accountability-v1",
                                                       outcome_fields))
            or outcomes.authority != "DECLARED_PAPER_OUTCOME_DIAGNOSTICS_ONLY"
            or outcomes.authorizes_orders or outcomes.establishes_causal_regret
            or len(outcomes.rows) != len(im) or {x.intent for x in outcomes.rows} != set(im)
            or any(x.root != im[x.intent].root or x.planned_quantity != im[x.intent].quantity
                   for x in outcomes.rows)):
        raise ValueError("attribution evidence scope")
    replay = Replay(c, model, capture, market)
    if replay.pin != outcomes.admission_sha256:
        raise ValueError("attribution capture differs from modeled outcome")
    blockers = set(outcomes.comparison_blockers)
    if a.frozen or not a.checkpoint_verified or any(o.working for o in a.orders) or a.open_micro:
        blockers.add("UNRESOLVED_PAPER_LIFECYCLE")
    fills = []
    by_intent: dict[str, list[FillBenchmark]] = {i: [] for i in im}
    for f in a.fills:
        i = im[f.intent]
        executed = f.executed_ms*NS
        unit = f.quantity*TICK_CENTS[i.root]
        fee = 2*f.fee_cents
        actual_cash = -2*f.side*f.price_ticks*unit
        segments = [b for b in replay.books.get(i.symbol, ())
                    if b.segment.start_ns <= executed < b.segment.end_ns]
        quote_clock = bid = ask = mid = touch = None
        status = "BENCHMARK_UNKNOWN"
        if len(segments) == 1:
            b = segments[0]
            index = bisect_left(b.clocks, executed)-1
            if index >= 0:
                q = b.snapshots[index]
                clock = b.clocks[index]
                if (0 < executed-clock <= policy.max_benchmark_age_ns
                        and 0 < executed-q.event_ns <= policy.max_benchmark_age_ns
                        and min(q.bid_size, q.ask_size) >= f.quantity):
                    quote_clock, bid, ask = clock, q.bid, q.ask
                    mid = -f.side*(bid+ask)*unit
                    touch = -2*f.side*(ask if f.side == 1 else bid)*unit
                    status = "PREEXECUTION_QUOTE_BENCHMARK"
        if mid is None:
            blockers.add("FILL_BENCHMARK_MISSING")
        row = FillBenchmark(f.fill_id, i.identity, quote_clock, bid, ask, actual_cash, fee, mid,
                            touch, status)
        fills.append(row)
        by_intent[i.identity].append(row)
    rows = []
    for r in outcomes.rows:
        fs = by_intent[r.intent]
        fees = sum(f.fees_twice_cents for f in fs)
        actual = None if r.declared_paper_net_cents is None else 2*r.declared_paper_net_cents
        modeled = None if r.modeled.net_cents is None else 2*r.modeled.net_cents
        if actual is not None and actual != sum(f.actual_cash_twice_cents for f in fs)-fees:
            raise ValueError("reconciled net differs from actual signed journal cash flows")
        findings = set()
        mid = spread = shortfall = timing = friction = gap = None
        if actual is None:
            findings.add("UNKNOWN_REALIZED_OUTCOME")
        elif any(f.midpoint_cash_twice_cents is None or f.touch_cash_twice_cents is None
                 for f in fs):
            findings.add("UNKNOWN_FILL_BENCHMARK")
        else:
            mid = sum(f.midpoint_cash_twice_cents or 0 for f in fs)
            touch_net = sum(f.touch_cash_twice_cents or 0 for f in fs)
            spread = mid-touch_net
            shortfall = touch_net-actual-fees
            if actual != mid-spread-shortfall-fees:
                raise ValueError("cash decomposition identity")
            if fees >= 2*policy.material_gap_cents:
                findings.add("MATERIAL_REALIZED_FEES")
            if shortfall >= 2*policy.material_gap_cents:
                findings.add("MATERIAL_TOUCH_SHORTFALL")
            if (r.state == "FULL_ROUND_TRIP" and modeled is not None
                    and r.modeled.midpoint_net_twice_cents is not None
                    and r.modeled.friction_twice_cents is not None):
                timing = mid-r.modeled.midpoint_net_twice_cents
                friction = r.modeled.friction_twice_cents
                gap = actual-modeled
                if gap != timing-spread-shortfall-fees+friction:
                    raise ValueError("model gap decomposition identity")
                if timing <= -2*policy.material_gap_cents:
                    findings.add("MATERIAL_MODELED_TIMING_GAP")
            else:
                findings.add("UNMATCHED_MODEL_QUANTITY_OR_PATH")
        if actual is not None and actual < 0 and not findings:
            findings.add("UNEXPLAINED_NEGATIVE_REALIZED_RETURN")
        rows.append(Attribution(r.intent, r.root, actual, modeled, fees, mid, spread, shortfall,
                                timing, friction, gap, tuple(sorted(findings))))
    fields = (pin, a.report_sha256, outcomes.report_sha256, stable_hash(policy), replay.pin,
              tuple(fills), tuple(rows), tuple(sorted(blockers)))
    return Report(*fields, stable_hash(("apex-loss-attribution-v1", fields)))
