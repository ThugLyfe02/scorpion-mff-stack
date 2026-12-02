"""Offline, reproducible failure rehearsals against the actual paper primitives.

Every account, clock, quote and venue response is synthetic. Temporary databases
cannot be supplied by a caller. The venue below has no HTTP implementation and
never reads credentials. Results are regression evidence, not host certification.
"""
from __future__ import annotations

import hashlib
import itertools
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .config import EXECUTION_COMPONENT, load_forward_rules
from .delivery import (
    PaperAccountSnapshot,
    PaperDeliveryError,
    PaperDeliveryLedger,
    PaperOrderRequest,
    PaperRiskPolicy,
    PaperVenueOrder,
)
from .execution_model import strict_paper_schedule
from .fail_safe_control import NoTradeSafetyLatch
from .paper_journal_view import TrustedPaperJournalView
from .paper_trade_updates import PaperStreamGate, PaperTradeUpdate
from .paper_venue import (
    AlpacaEquityPaperVenue,
    _durable_prefix,
    cancel_paper_order,
    dispatch_paper_intent,
    recover_paper_orders,
)
from .provenance import stable_hash
from .session_service import Journal, JournalError

_DAY = date(2026, 11, 24)
_OPEN = datetime(2026, 11, 24, 14, 30, tzinfo=UTC)
_CLOSE = datetime(2026, 11, 24, 21, 0, tzinfo=UTC)
_NOW = _OPEN + timedelta(minutes=12)
_ACCOUNT = "00000000-0000-0000-0000-000000000001"
_VENUE = "00000000-0000-0000-0000-000000000002"
_POLICY = PaperRiskPolicy(
    _ACCOUNT, _DAY, Decimal("100"), Decimal("150"), Decimal("100"), Decimal("100"),
    Decimal("5"), 4, (("XYZ", "synthetic"),),
)


@dataclass(frozen=True, slots=True)
class LabCheck:
    name: str
    actual: str
    expected: str
    passed: bool


@dataclass(frozen=True, slots=True)
class LabCase:
    name: str
    checks: tuple[LabCheck, ...]
    passed: bool


@dataclass(frozen=True, slots=True)
class StreamSchedule:
    events: tuple[str, ...]
    snapshot: str
    expected_ready: bool
    actual_ready: bool
    passed: bool


@dataclass(frozen=True, slots=True)
class RuntimeLabReport:
    schema: str
    authority: str
    implementation_sha256: str
    rules_sha256: str
    cases: tuple[LabCase, ...]
    stream_schedules: tuple[StreamSchedule, ...]
    passed: bool
    evidence_sha256: str
    synthetic_inputs: bool = True
    network_calls: int = 0
    authorizes_orders: bool = False
    resume_authorized: bool = False
    training_authorized: bool = False
    promotion_authorized: bool = False
    certifies_deployment: bool = False


def _check(name: str, actual: object, expected: object) -> LabCheck:
    return LabCheck(name, str(actual), str(expected), actual == expected)


def _case(name: str, *checks: LabCheck) -> LabCase:
    return LabCase(name, checks, all(check.passed for check in checks))


def _refused(operation: Callable[[], object]) -> bool:
    try:
        operation()
    except (PaperDeliveryError, JournalError):
        return True
    return False


class _SyntheticVenue(AlpacaEquityPaperVenue):
    """No environment/HTTP initialization; override every used venue method."""

    def __init__(self) -> None:
        self.account_id = _ACCOUNT
        self.now = _NOW
        self.orders: tuple[PaperVenueOrder, ...] = ()
        self.posts = 0
        self.cancels = 0

    def _request(
        self, method: str, path: str, payload: dict[str, object] | None = None,
    ) -> tuple[int, bytes]:
        raise RuntimeError("offline runtime lab has no network transport")

    def snapshot(self, session_date: date) -> PaperAccountSnapshot:
        if session_date != _DAY:
            raise PaperDeliveryError("synthetic account scope")
        held = sum(order.filled for order in self.orders)
        cash = Decimal("1000") - sum((o.notional for o in self.orders), Decimal(0))
        return PaperAccountSnapshot(
            _ACCOUNT, self.now, cash, cash, self.orders,
            (("XYZ", held),) if held else (), stable_hash(self.orders), False,
        )

    def market_open(self, now: datetime) -> bool:
        return _OPEN <= now < _CLOSE

    def submit_once(self, request: PaperOrderRequest, client_id: str) -> tuple[PaperVenueOrder, str]:
        self.posts += 1
        self.orders = (PaperVenueOrder(
            client_id, _VENUE, request.symbol, request.side, request.quantity, request.limit,
            0, None, "WORKING", self.now, self.now,
        ),)
        raise OSError("synthetic response lost after venue acceptance")

    def lookup(self, client_id: str) -> tuple[PaperVenueOrder, str] | None:
        matches = [o for o in self.orders if o.client_id == client_id]
        return (matches[0], stable_hash(matches[0])) if matches else None

    def cancel_once(self, venue_id: str) -> None:
        if venue_id != _VENUE:
            raise PaperDeliveryError("synthetic cancellation identity")
        self.cancels += 1
        raise OSError("synthetic response lost after cancellation submission")


def _source(path: Path) -> tuple[Journal, int]:
    rules = load_forward_rules()
    received = _NOW - timedelta(minutes=2)
    schedule = strict_paper_schedule(
        received, received, rules, session_open=_OPEN, session_close=_CLOSE,
    )
    source = Journal(path, require_lossless=True, retain_durable_view=True)
    try:
        source.submit({
            "kind": "session_start", "mode": "PAPER", "session_date": str(_DAY),
            "rules_sha256": rules.sha256, "signal_ingress_enabled": True, "latch_armed": True,
            "market_capture_enabled": True, "market_dataset": "XNAS.ITCH",
            "market_schema": "mbp-1", "ts_utc": _OPEN.isoformat(),
        })
        source.submit({
            "kind": "decision", "action": "schedule_entry", "call_id": "synthetic",
            "ticker": "XYZ", "rules_sha256": rules.sha256,
            "source_ts_utc": received.isoformat(), "received_ts_utc": received.isoformat(),
            "ts_utc": received.isoformat(), "revision_id": "d" * 64,
            "content_sha256": "e" * 64,
        })
        seq = source.submit({
            "kind": "intent", "call_id": "synthetic", "ticker": "XYZ",
            "rules_sha256": rules.sha256, "mode": "PAPER", "status": "PAPER_INTENT_ONLY",
            "chase": False, "conditional_on": None, "limit": "10.00", "quantity": 6,
            "reference_price": "10.00", "ts_utc": _NOW.isoformat(),
            "scheduled_entry_ts_utc": schedule.entry_ts.isoformat(),
            "scheduled_chase_ts_utc": schedule.chase_ts.isoformat(),
            "scheduled_exit_ts_utc": schedule.exit_ts.isoformat(),
            "quote_evidence": {
                "bid": "9.99", "ask": "10.01", "observed_ts_utc": _NOW.isoformat(),
                "ts_event_ns": int(_NOW.timestamp()) * 1_000_000_000,
                "recv_mono_ns": 100, "decision_mono_ns": 100, "source_age_ns": 0,
            },
        })
        deadline = time.monotonic() + 5
        while source.durable_sequence < seq:
            source.check()
            if time.monotonic() >= deadline:
                raise JournalError("runtime_lab_durable_deadline")
            time.sleep(0.001)
        return source, seq
    except BaseException:
        source.close()
        raise


def _ledger_drills(path: Path) -> tuple[LabCase, ...]:
    venue = _SyntheticVenue()
    ledger = PaperDeliveryLedger(path / "synthetic.db", _POLICY)
    opened = ledger.initialize(venue.snapshot(_DAY), now=_NOW)
    # This latch belongs only to the freshly created temporary synthetic fixture.
    latch_path = path / "synthetic-latch.db"
    NoTradeSafetyLatch(latch_path).clear_no_trade(
        EXECUTION_COMPONENT, operator="offline-synthetic-fixture",
        reason="local rehearsal fixture only", source_release_id="synthetic", now=_NOW,
    )
    source, seq = _source(path / "synthetic.jsonl")
    try:
        view = TrustedPaperJournalView(source)

        def dispatch(head: str) -> object:
            return dispatch_paper_intent(
                ledger, venue, journal=source.path, seq=seq, expected_head=head,
                latch_path=latch_path, clock=lambda: venue.now, journal_view=view,
            )

        dispatch(opened.chain_sha256)
        uncertain = ledger.status()
        accepted = venue.orders
        venue.orders = ()  # Simulate a temporarily absent order and lookup.
        absent = recover_paper_orders(
            ledger, venue, expected_head=uncertain.chain_sha256, clock=lambda: venue.now,
        )
        retry_refused = _refused(lambda: dispatch(absent.chain_sha256))
        lost_ack = _case(
            "lost_ack_and_absent_order",
            _check("local_state", uncertain.orders[0].state, "DISPATCH_UNCERTAIN"),
            _check("missing_order_retains_reservation", absent.session_buy_commitment_usd, 60),
            _check("missing_order_does_not_resolve", "unresolved_order_state" in absent.blockers,
                   True),
            _check("duplicate_dispatch_refused", retry_refused, True),
            _check("synthetic_submission_count", venue.posts, 1),
        )
        venue.orders = accepted
        recovered = recover_paper_orders(
            ledger, venue, expected_head=absent.chain_sha256, clock=lambda: venue.now,
        )
        key = recovered.orders[0].client_id
        cancelled = cancel_paper_order(
            ledger, venue, client_id=key, expected_head=recovered.chain_sha256,
            clock=lambda: venue.now,
        )
        retry_cancel_refused = _refused(lambda: cancel_paper_order(
            ledger, venue, client_id=key, expected_head=cancelled.chain_sha256,
            clock=lambda: venue.now,
        ))
        venue.now += timedelta(seconds=1)
        venue.orders = (replace(accepted[0], state="CANCELLED", filled=3,
                                average=Decimal("9.90"), updated=venue.now),)
        terminal = recover_paper_orders(
            ledger, venue, expected_head=ledger.status().chain_sha256, clock=lambda: venue.now,
        )
        uncertain_cancel = _case(
            "cancel_uncertainty_and_fill_race",
            _check("unacknowledged_cancel_state", cancelled.orders[0].state, "CANCEL_UNCERTAIN"),
            _check("cancel_keeps_full_reservation", cancelled.session_buy_commitment_usd, 60),
            _check("duplicate_cancel_refused", retry_cancel_refused, True),
            _check("synthetic_cancellation_count", venue.cancels, 1),
            _check("filled_inventory_retained", terminal.expected_positions, (("XYZ", 3),)),
            _check("only_unfilled_exposure_released", terminal.session_buy_commitment_usd,
                   Decimal("29.70")),
        )
        venue.orders = accepted  # A later response must not undo a terminal fill.
        regression = _refused(lambda: recover_paper_orders(
            ledger, venue, expected_head=terminal.chain_sha256, clock=lambda: venue.now,
        ))
        fork_refused = _refused(lambda: ledger.status(expected_head=opened.chain_sha256))
        integrity = _case(
            "terminal_regression_and_stale_ledger_parent",
            _check("terminal_regression_refused", regression, True),
            _check("stale_parent_refused", fork_refused, True),
            _check("ledger_head_unchanged", ledger.status().chain_sha256, terminal.chain_sha256),
        )
        return lost_ack, uncertain_cancel, integrity
    finally:
        source.close()


def _journal_drill(path: Path) -> LabCase:
    source, _ = _source(path / "journal-tamper.jsonl")
    view = TrustedPaperJournalView(source)
    try:
        original = view.read(source.path)
        changed = source.path.read_bytes().replace(b'"ticker": "XYZ"', b'"ticker": "ABC"')
        source.path.write_bytes(changed)
        preserved = view.read(source.path) == original
        disk_refused = _refused(lambda: _durable_prefix(source.path))
    finally:
        seal_refused = _refused(source.close)
    return _case(
        "same_size_disk_mutation",
        _check("cached_admitted_bytes_unchanged", preserved, True),
        _check("standalone_reader_refuses_mutation", disk_refused, True),
        _check("corrupt_disk_cannot_seal", seal_refused, True),
    )


def _stream_schedules() -> tuple[StreamSchedule, ...]:
    """Enumerate every ordering of five events respecting their causal constraints.

    The independent oracle asks whether any disconnect/update occurred after
    REST began and whether that response covers the last fill. It does not read
    the gate's private generation or reconciliation fields.
    """
    working = PaperVenueOrder(
        "synthetic", _VENUE, "XYZ", "buy", 6, Decimal("10"), 0, None, "WORKING", _NOW, _NOW,
    )
    partial = replace(working, filled=3, average=Decimal("9.90"), state="PARTIAL",
                      updated=_NOW+timedelta(seconds=1))
    schedules: list[StreamSchedule] = []
    events = ("rest_begin", "fill_hint", "rest_complete", "disconnect", "reconnect")
    for order in itertools.permutations(events):
        indices = {name: order.index(name) for name in events}
        if indices["rest_begin"] > indices["rest_complete"]:
            continue
        if indices["disconnect"] > indices["reconnect"]:
            continue
        if indices["disconnect"] < indices["fill_hint"] < indices["reconnect"]:
            continue  # No server message can be received while the socket is absent.
        for fresh in (False, True):
            gate = PaperStreamGate()
            gate.subscribed()
            gate.reconciled(gate.reconciliation_token(), clear=True)
            token: tuple[int, int] | None = None
            connected, ready, rest_active, invalidated, saw_fill = True, True, False, False, False
            oracle_matches = True
            for event in order:
                if event == "rest_begin":
                    token = gate.reconciliation_token()
                    rest_active, invalidated = connected, False
                elif event == "fill_hint":
                    gate.accept(PaperTradeUpdate(
                        "partial_fill", partial, stable_hash(partial), stable_hash(partial),
                        _NOW+timedelta(seconds=1),
                    ))
                    saw_fill, ready, invalidated = True, False, True
                elif event == "disconnect":
                    gate.disconnected()
                    connected, ready, invalidated = False, False, True
                elif event == "reconnect":
                    gate.subscribed()
                    connected, ready, invalidated = True, False, True
                else:
                    cleared = gate.reconciled(token, clear=True,
                                              observations=(partial if fresh else working,))
                    expected_clear = rest_active and connected and not invalidated and (
                        not saw_fill or fresh
                    )
                    oracle_matches = oracle_matches and cleared == expected_clear
                    ready = ready or expected_clear
                oracle_matches = oracle_matches and gate.state.ready == ready
            schedules.append(StreamSchedule(
                order, "covers_fill" if fresh else "lags_fill", ready, gate.state.ready,
                oracle_matches,
            ))
    return tuple(schedules)


def run_paper_runtime_lab() -> RuntimeLabReport:
    """Run the fixed local suite. No paths, accounts, credentials or knobs are accepted."""
    modules = (
        "paper_runtime_lab.py", "paper_trade_updates.py", "paper_journal_view.py",
        "paper_venue.py", "paper_worker.py", "session_service.py", "delivery.py",
        "fail_safe_control.py",
    )
    fingerprint = stable_hash({
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in modules
    })
    with tempfile.TemporaryDirectory(prefix="scorpion-offline-rehearsal-") as folder:
        root = Path(folder)
        cases = (*_ledger_drills(root), _journal_drill(root))
    schedules = _stream_schedules()
    passed = all(case.passed for case in cases) and bool(schedules) and all(
        item.passed for item in schedules
    )
    report = RuntimeLabReport(
        "scorpion.paper-runtime-lab.v1", "OFFLINE_REHEARSAL_ONLY", fingerprint,
        load_forward_rules().sha256, cases, schedules, passed, "",
    )
    return replace(report, evidence_sha256=stable_hash(asdict(report)))
