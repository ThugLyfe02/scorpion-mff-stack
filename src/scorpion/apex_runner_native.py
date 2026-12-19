"""Native-time split/runner execution paths and funded-account survival.

Synthetic/observed BBO models only; no queue priority, intragap bound, broker,
firm-rule verification or authority. Every money value is integer US cents.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import product

from .apex_futures import ROOTS, TICK_CENTS, Contract, Plan, Signal, identifier, integer
from .apex_native import NS, NativeAdmission, NativePolicy, Segment, Snapshot, _Book, _forward
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class RunnerPolicy:
    name: str
    quantity: int
    partial_quantity: int
    target_ticks: int
    stop_ticks: int
    runner_trail_ticks: int

    def __post_init__(self) -> None:
        identifier(self.name)
        integer(self.quantity, 1, 10)
        integer(self.partial_quantity, 0, self.quantity-1)
        integer(self.target_ticks, 1, 100_000)
        integer(self.stop_ticks, 1, 100_000)
        integer(self.runner_trail_ticks, 0, 100_000)


@dataclass(frozen=True, slots=True)
class PathMark:
    ns: int
    remaining: int
    realized_cents: int
    liquidation_cents: int
    event: str
    executed_quantity: int


@dataclass(frozen=True, slots=True)
class RunnerPath:
    signal: str
    symbol: str | None
    policy: str
    delay_ms: int
    stress_ticks: int
    state: str
    marks: tuple[PathMark, ...]
    net_cents: int | None


@dataclass(frozen=True, slots=True)
class RunnerReport:
    plan_sha256: str
    admission_sha256: str
    policy_sha256: str
    paths: tuple[RunnerPath, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_actual_fills: bool = False
    authorizes_orders: bool = False


def _good(q: Snapshot, clock: int, p: NativePolicy, needed: int, side: int,
          stress: int) -> bool:
    available = q.ask_size if side == 1 else q.bid_size
    return (clock-q.event_ns <= p.max_quote_age_ns and available >= needed
            and q.bid > stress)


def _simulate(s: Signal, c: Contract, book: _Book, p: NativePolicy, policy: RunnerPolicy,
              horizon: int, delay: int, stress: int) -> RunnerPath:
    prefix = (s.identity, c.symbol, policy.name, delay, stress)
    start = s.received_ms*NS
    decision = start+delay*NS
    end = start+horizon*NS
    marks: list[PathMark] = []

    def unknown(state: str) -> RunnerPath:
        return RunnerPath(*prefix, state, tuple(marks), None)

    if decision >= end:
        return unknown("WINDOW_EXPIRED")
    i = _forward(book, decision, min(end-1, decision+p.max_decision_wait_ns))
    j = _forward(book, end, end+p.max_decision_wait_ns)
    if i is None or j is None or i >= j:
        return unknown("ENDPOINT_UNKNOWN")
    q = book.snapshots[i]
    now = book.clocks[i]
    qty = policy.quantity
    if not _good(q, now, p, qty, s.side, stress):
        return unknown("ENTRY_LIQUIDITY_UNKNOWN")
    entry = q.price(s.side, stress)
    unit = TICK_CENTS[c.root]
    fee = c.fee_cents
    realized = -qty*fee
    last = now
    peak = stop = -policy.stop_ticks
    partial_done = False
    pending: tuple[int, int, str] | None = None
    for k in range(i, j+1):
        q, now = book.snapshots[k], book.clocks[k]
        if now-last > p.max_quote_gap_ns or not _good(q, now, p, qty, -s.side, stress):
            return unknown("PATH_OR_LIQUIDITY_UNKNOWN")
        last = now
        exit_px = q.price(-s.side, stress)
        favorable = s.side*(exit_px-entry)
        event, executed = ("ENTRY", qty) if k == i else ("MARK", 0)
        # Evaluate pre-fill liquidation before mutating any position. A gap
        # beyond the wait bound cannot silently become a successful exit.
        if pending is not None:
            trigger, amount, reason = pending
            if now > trigger+p.max_decision_wait_ns:
                return unknown("EXIT_WAIT_UNKNOWN")
            if now > trigger and q.event_ns > trigger:
                executed = amount
                realized += amount*(favorable*unit-fee)
                qty -= amount
                event = reason
                partial_done |= reason == "PARTIAL"
                pending = None
        if k == j and qty:
            # Fixed horizon has its own strictly subsequent execution quote.
            # A pending order cannot be double-counted; ambiguous unfilled
            # partial/stop at the endpoint blocks the whole path.
            if pending is not None or executed:
                return unknown("ENDPOINT_ORDER_CONFLICT")
            executed = qty
            realized += qty*(favorable*unit-fee)
            qty = 0
            event = "HORIZON"
        liquidation = realized+qty*(favorable*unit-fee)
        marks.append(PathMark(now, qty, realized, liquidation, event, executed))
        if not qty:
            return RunnerPath(*prefix, "MODELED", tuple(marks), realized)
        if pending is not None:
            continue
        peak = max(peak, favorable)
        if partial_done and policy.runner_trail_ticks:
            stop = max(stop, peak-policy.runner_trail_ticks)
        if favorable <= stop:
            pending = (now, qty, "STOP")
        elif not partial_done and policy.partial_quantity and favorable >= policy.target_ticks:
            pending = (now, policy.partial_quantity, "PARTIAL")
    return unknown("UNFINISHED")


def run_paths(plan: Plan, admission: NativeAdmission, p: NativePolicy,
              policies: tuple[RunnerPolicy, ...], size: str) -> RunnerReport:
    material = (admission.contract_sha256, admission.records_sha256, admission.review_sha256,
                admission.audits)
    if (admission.contract_sha256 != stable_hash(plan.contracts)
            or admission.report_sha256 != stable_hash(("apex-native-admission-v1", material))):
        raise ValueError("native admission binding")
    if (size not in ("MINI", "MICRO") or not 1 <= len(policies) <= 32
            or len({v.name for v in policies}) != len(policies)
            or any(v.quantity > (10 if size == "MICRO" else 1) for v in policies)
            or len({v.quantity for v in policies}) != 1):
        raise ValueError("matched sizing and policy roster required")
    if len(plan.signals)*len(policies)*len(plan.delays_ms)*len(plan.stress_ticks) > 50_000:
        raise ValueError("runner cell bound")
    books: dict[str, list[tuple[Segment, _Book]]] = {}
    for a in admission.audits:
        if not a.blockers and a.snapshots:
            books.setdefault(a.segment.symbol, []).append((
                a.segment, _Book(a.snapshots, tuple(q.recv_ns+p.modeled_capture_lag_ns
                                                    for q in a.snapshots))))
    results: list[RunnerPath] = []
    work = 0
    for s in plan.signals:
        start = s.received_ms*NS
        end = start+plan.horizon_ms*NS+p.max_decision_wait_ns
        root = ROOTS[s.underlying][int(size == "MICRO")]
        contracts = [c for c in plan.contracts if c.root == root
                     and c.start_ms*NS <= start < end < c.end_ms*NS]
        for policy, delay, stress in product(policies, plan.delays_ms, plan.stress_ticks):
            prefix = (s.identity, contracts[0].symbol if len(contracts) == 1 else None,
                      policy.name, delay, stress)
            if s.kind != "DIRECTIONAL" or len(contracts) != 1:
                results.append(RunnerPath(*prefix, "THESIS_OR_ROLL_UNKNOWN", (), None))
                continue
            contract = contracts[0]
            matches = [b for seg, b in books.get(contract.symbol, [])
                       if seg.start_ns+p.modeled_capture_lag_ns <= start-p.max_quote_age_ns
                       and end < seg.end_ns+p.modeled_capture_lag_ns]
            if len(matches) != 1:
                results.append(RunnerPath(*prefix, "SEGMENT_UNKNOWN", (), None))
                continue
            book = matches[0]
            lo = bisect_left(book.clocks, start)
            hi = bisect_right(book.clocks, end)
            work += hi-lo
            if work > 4_000_000:
                raise ValueError("runner work bound")
            result = _simulate(s, contract, _Book(book.snapshots[lo:hi], book.clocks[lo:hi]),
                               p, policy, plan.horizon_ms, delay, stress)
            results.append(result)
    values = (stable_hash(plan), admission.report_sha256, stable_hash((p, policies, size)),
              tuple(results))
    return RunnerReport(*values, stable_hash(("apex-native-runners-v1", values)))


@dataclass(frozen=True, slots=True)
class Session:
    identity: str
    start_ns: int
    end_ns: int
    signals: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.identity)
        integer(self.start_ns, 1, 4_102_444_800_000_000_000)
        integer(self.end_ns, self.start_ns+1, 4_102_444_800_000_000_000)
        if not self.signals or len(set(self.signals)) != len(self.signals):
            raise ValueError("session signal roster")
        for signal in self.signals:
            identifier(signal)


@dataclass(frozen=True, slots=True)
class AccountPolicy:
    trailing_mode: str
    loss_cents: int
    daily_loss_cents: int
    target_cents: int
    minimum_sessions: int
    consistency_bps: int
    floor_cap_cents: int | None = None

    def __post_init__(self) -> None:
        if self.trailing_mode not in ("STATIC", "INTRADAY", "SESSION_CLOSE"):
            raise ValueError("drawdown semantics")
        for value in (self.loss_cents, self.daily_loss_cents, self.target_cents):
            integer(value, 1, 100_000_000)
        integer(self.minimum_sessions, 1, 1000)
        integer(self.consistency_bps, 1, 10_000)
        if self.floor_cap_cents is not None:
            integer(self.floor_cap_cents, -self.loss_cents, 100_000_000)


@dataclass(frozen=True, slots=True)
class SessionResult:
    session: str
    state: str
    closed_cents: int
    peak_cents: int
    floor_cents: int
    breach_ns: int | None
    trades: int


@dataclass(frozen=True, slots=True)
class AccountReport:
    runner_sha256: str
    configuration_sha256: str
    sessions: tuple[SessionResult, ...]
    status: str
    final_closed_cents: int | None
    report_sha256: str
    authority: str = "ILLUSTRATIVE_RESEARCH_ONLY"
    verifies_prop_firm_rules: bool = False
    authorizes_orders: bool = False


def account_survival(report: RunnerReport, sessions: tuple[Session, ...], policy: AccountPolicy,
                     arm: str, delay: int, stress: int, stop_on_target: bool = True) -> AccountReport:
    if type(stop_on_target) is not bool:
        raise ValueError("stop-on-target flag")
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    if report.report_sha256 != stable_hash(("apex-native-runners-v1", raw)):
        raise ValueError("runner report digest")
    if (not 1 <= len(sessions) <= 1000 or len({s.identity for s in sessions}) != len(sessions)
            or any(a.end_ns > b.start_ns for a, b in zip(sessions, sessions[1:], strict=False))):
        raise ValueError("session order")
    selected = [r for r in report.paths if (r.policy, r.delay_ms, r.stress_ticks)
                == (arm, delay, stress)]
    lookup = {r.signal: r for r in selected}
    ids = [i for s in sessions for i in s.signals]
    if len(ids) != len(set(ids)) or len(lookup) != len(selected) or set(ids) != set(lookup):
        raise ValueError("complete fixed-arm roster required")
    equity = peak = largest_day = 0
    results: list[SessionResult] = []
    status = "TARGET_NOT_REACHED"

    def floor() -> int:
        value = peak-policy.loss_cents
        return min(value, policy.floor_cap_cents) if policy.floor_cap_cents is not None else value

    for session in sessions:
        opening, prior, trades = equity, session.start_ns-1, 0
        breach = None
        for identity in session.signals:
            row = lookup[identity]
            if (row.state != "MODELED" or not row.marks or row.net_cents is None
                    or row.marks[0].ns <= prior or row.marks[-1].ns >= session.end_ns
                    or row.marks[-1].remaining or row.marks[-1].realized_cents != row.net_cents
                    or any(a.ns >= b.ns for a, b in zip(row.marks, row.marks[1:], strict=False))):
                status = "UNKNOWN_OR_OVERLAPPING_PATH"
                break
            for mark in row.marks:
                marked = equity+mark.liquidation_cents
                if policy.trailing_mode == "INTRADAY":
                    peak = max(peak, marked)
                if marked <= max(floor(), opening-policy.daily_loss_cents):
                    status, breach = "MODELED_BREACH", mark.ns
                    break
            if breach is not None:
                break
            equity += row.net_cents
            prior = row.marks[-1].ns
            trades += 1
        if status in ("MODELED_BREACH", "UNKNOWN_OR_OVERLAPPING_PATH"):
            results.append(SessionResult(session.identity, status, equity, peak, floor(),
                                         breach, trades))
            break
        if policy.trailing_mode == "SESSION_CLOSE":
            peak = max(peak, equity)
        largest_day = max(largest_day, equity-opening)
        results.append(SessionResult(session.identity, "COMPLETE", equity, peak, floor(), None,
                                     trades))
        if (equity >= policy.target_cents and len(results) >= policy.minimum_sessions
                and largest_day*10_000 <= equity*policy.consistency_bps):
            status = "MODELED_TARGET"
            if stop_on_target:
                break
        else:
            status = "TARGET_NOT_REACHED"
    final = None if status in ("MODELED_BREACH", "UNKNOWN_OR_OVERLAPPING_PATH") else equity
    result = (report.report_sha256, stable_hash((sessions, policy, arm, delay, stress,
                                     stop_on_target)),
              tuple(results), status, final)
    return AccountReport(*result, stable_hash(("apex-account-survival-v1", result)))
