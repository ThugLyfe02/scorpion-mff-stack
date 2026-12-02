"""Reproducible full-account paper closeout, with a frozen independent review.

No signing, credential use, order dispatch or inferred zero fees. The complete
account declaration is independently reviewed; provider authenticity is not
established merely by matching local fingerprints.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .delivery import PaperAccountSnapshot, PaperDeliveryLedger
from .execution_meta_labels import (
    PaperOutcomeAdmission,
    PaperOutcomeLabel,
    _bounded_bytes,
    _stamp,
    _unique_json,
)
from .paper_evidence_collector import (
    _private_write,
    outcome_draft_material,
    replay_venue_artifact,
    verify_reviewed_outcomes,
)
from .paper_raw_evidence import (
    parse_fee_statement,
    pinned_bytes,
    replay_account_activity_artifact,
    replay_opening_artifact,
    validate_account_activity,
)
from .paper_venue import load_paper_risk_policy
from .paper_worker import load_worker_authorization
from .provenance import canonical_json
from .reconciliation import (
    PaperRoundTripReport,
    _check_exit,
    _parse_exit,
    _route_entries,
    reconcile_paper_round_trips,
)
from .session_calendar import session_hours
from .session_service import read_verified_paper_records


@dataclass(frozen=True, slots=True)
class RoundTripDraftInputs:
    admission: PaperOutcomeAdmission
    outcome_draft: Path
    outcome_draft_pin: str
    audit_path: Path
    worker_config: Path
    worker_pin: str
    risk_path: Path
    ledger_path: Path
    ledger_head: str
    opening_source: Path
    opening_pin: str
    activity_source: Path
    activity_pin: str
    fee_source: Path
    fee_pin: str


@dataclass(frozen=True, slots=True)
class RoundTripDraftReceipt:
    source_sha256: str
    draft_sha256: str
    outcome_export_sha256: str
    ledger_head: str
    opening_source_sha256: str
    activity_source_sha256: str
    fee_source_sha256: str
    entry_orders: int
    exit_orders: int
    suppressed_chases: int
    reconstructed_cash_change_usd: Decimal
    authority: str = "UNSIGNED_RESEARCH_DRAFT"
    certifies_economics: bool = False
    provider_authenticity_verified: bool = False
    certifies_provider_fee_finality: bool = False
    authorizes_orders: bool = False
    authorizes_training: bool = False


def _material(
    inputs: RoundTripDraftInputs, *, collected: datetime,
) -> tuple[bytes, bytes, RoundTripDraftReceipt]:
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        return _material_exact(inputs, collected=collected)


def _material_exact(
    inputs: RoundTripDraftInputs, *, collected: datetime,
) -> tuple[bytes, bytes, RoundTripDraftReceipt]:
    admission = inputs.admission
    outcome = verify_reviewed_outcomes(
        admission, draft_path=inputs.outcome_draft, draft_pin=inputs.outcome_draft_pin,
    )
    regenerated, original_receipt = outcome_draft_material(
        journal=admission.journal_path, audit_path=inputs.audit_path,
        worker_config=inputs.worker_config, worker_pin=inputs.worker_pin,
        risk_path=inputs.risk_path, ledger_path=inputs.ledger_path,
        ledger_head=inputs.ledger_head, trust_path=admission.trust_path,
        trust_pin=admission.expected_trust_sha256, source=admission.source_artifact_path,
        source_pin=outcome.source_artifact_sha256,
    )
    if regenerated != pinned_bytes(inputs.outcome_draft, inputs.outcome_draft_pin):
        raise ValueError("round-trip entry draft no longer reproduces original sources")
    auth = load_worker_authorization(inputs.worker_config, inputs.worker_pin)
    policy = load_paper_risk_policy(inputs.risk_path, auth.risk_pin)
    day, account = policy.session_date, policy.account_id
    hours = session_hours(day)
    if hours is None:
        raise ValueError("round-trip non-session")
    capture, venue = replay_venue_artifact(
        admission.source_artifact_path, outcome.source_artifact_sha256, account=account, day=day,
    )
    opening_receipt, opening = replay_opening_artifact(
        inputs.opening_source, inputs.opening_pin, account=account, day=day,
    )
    activity_receipt, activities = replay_account_activity_artifact(
        inputs.activity_source, inputs.activity_pin, account=account, day=day,
    )
    if (
        capture.blockers or activity_receipt.cutoff != capture.started_at
        or outcome.reviewed_ts_utc is None or collected.tzinfo is None
        or collected.utcoffset() is None
        or not max(capture.completed_at, opening_receipt.completed_at,
                   activity_receipt.completed_at, outcome.reviewed_ts_utc) <= collected
        <= admission.as_of
        or len({inputs.opening_pin, inputs.activity_pin, inputs.fee_pin,
                outcome.source_artifact_sha256, outcome.export_sha256,
                outcome.journal_sha256}) != 6
    ):
        raise ValueError("round-trip raw-source chronology or independence binding")
    fees = parse_fee_statement(
        inputs.fee_source, inputs.fee_pin, account=account, day=day,
        orders={order.venue_id for order in venue.orders},
    )
    validate_account_activity(
        activities, account=account, day=day, cutoff=capture.started_at,
        fills=venue.fills, fees=fees,
    )
    snap = PaperAccountSnapshot(
        account, capture.started_at, venue.cash, venue.buying_power, venue.orders,
        venue.positions, capture.source_artifact_sha256, venue.blocked,
    )
    status = PaperDeliveryLedger(inputs.ledger_path, policy).inspect_snapshot(
        snap, expected_head=inputs.ledger_head,
    )
    if status.blockers or status.expected_positions or status.cash_residual_usd is None:
        raise ValueError("round-trip ledger unresolved")
    movement = sum((order.notional * (1 if order.side == "sell" else -1)
                    for order in venue.orders), Decimal(0))
    implied_opening = venue.cash - status.cash_residual_usd - movement
    if implied_opening != opening.cash:
        raise ValueError("round-trip opening cash conflicts with pinned ledger")
    charges = sum((Decimal(str(fee["fees_usd"])) - Decimal(str(fee["rebates_usd"]))
                   for fee in fees), Decimal(0))
    if opening.cash + movement - charges != venue.cash:
        raise ValueError("round-trip exact fee-inclusive cash reconciliation failed")
    _, records = read_verified_paper_records(admission.journal_path)
    if (
        opening_receipt.completed_at > _stamp(records[0].get("ts_utc"))
        or _stamp(records[-1].get("ts_utc")) > capture.started_at
    ):
        raise ValueError("round-trip account window does not cover sealed session")
    grouped: dict[str, list[PaperOutcomeLabel]] = {}
    for label in outcome.labels:
        grouped.setdefault(label.call_id, []).append(label)
    suppressed: set[str] = set()
    for labels in grouped.values():
        initial = [label for label in labels if label.role == "INITIAL"]
        if len(initial) != 1:
            raise ValueError("round-trip initial roster")
        for label in labels:
            if label.role == "CHASE" and label.venue_order_id is None:
                if not initial[0].observed_fill_target:
                    raise ValueError("round-trip unobserved chase cannot be suppressed")
                suppressed.add(label.feature_sha256)
    active_by_call: dict[str, list[PaperOutcomeLabel]] = {}
    for call, labels in grouped.items():
        active, reasons = _route_entries(labels, suppressed)
        if reasons:
            raise ValueError("round-trip entry outcome is incomplete")
        active_by_call[call] = active
    times = dict(venue.terminal_times)
    fills = {order.venue_id: [fill for fill in venue.fills if fill.order_id == order.venue_id]
             for order in venue.orders}
    intents = {str(row["call_id"]): row for row in records
               if row.get("kind") == "conditional_exit_intent"}
    exit_orders: list[dict[str, object]] = []
    exited: set[str] = set()
    for record in status.orders:
        req, obs = record.request, record.observation
        if req.role != "EXIT":
            continue
        if obs is None or not obs.terminal or req.call_id in exited:
            raise ValueError("round-trip exit state or identity")
        exited.add(req.call_id)
        exit_row: dict[str, object] = {
            "call_id": req.call_id, "ticker": req.symbol, "intent_seq": req.intent_seq,
            "venue_order_id": obs.venue_id, "requested_quantity": req.quantity,
            "state": obs.state, "submitted_ts_utc": obs.submitted,
            "terminal_ts_utc": times[obs.venue_id], "limit": str(req.limit),
            "asset_class": "EQUITY", "side": "SELL", "currency": "USD",
            "quantity_unit": "SHARES", "fills": [{
                "fill_id": fill.identity, "quantity": fill.quantity, "price": str(fill.price),
                "filled_ts_utc": fill.when,
            } for fill in fills[obs.venue_id]],
        }
        exit_entries = active_by_call.get(req.call_id)
        intent = intents.get(req.call_id)
        if not exit_entries or intent is None:
            raise ValueError("round-trip exit lacks signed entry or conditional intent")
        bought = sum(label.filled_quantity or 0 for label in exit_entries)
        # Use the existing economic gate before publishing an unsigned draft.
        parsed = _parse_exit(_unique_json(canonical_json(exit_row).encode()))
        result = _check_exit(parsed, intent, exit_entries, ticker=req.symbol, bought=bought,
                             session_close=hours[1], through=capture.started_at)
        if result is None or result[0] != bought:
            raise ValueError("round-trip incomplete or censored exit")
        exit_orders.append(exit_row)
    for call, active in active_by_call.items():
        if any(label.filled_quantity for label in active) and call not in exited:
            raise ValueError("round-trip missing exit for confirmed inventory")
    source_raw = canonical_json({
        "schema": "scorpion.paper-closeout-source.v1", "authority": "RESEARCH_ONLY",
        "account_ref": account, "session_date": day, "journal_sha256": outcome.journal_sha256,
        "outcome_export_sha256": outcome.export_sha256,
        "outcome_draft_sha256": original_receipt.draft_sha256,
        "venue_source_sha256": outcome.source_artifact_sha256,
        "opening_source_sha256": inputs.opening_pin, "activity_source_sha256": inputs.activity_pin,
        "fee_source_sha256": inputs.fee_pin, "fee_format": "scorpion.order-fees.csv.v1",
        "worker_sha256": auth.digest, "risk_sha256": policy.digest,
        "worker_audit_sha256": original_receipt.worker_audit_sha256,
        "ledger_head": inputs.ledger_head, "collected_ts_utc": collected,
    }).encode()
    source_pin = hashlib.sha256(source_raw).hexdigest()
    draft_raw = canonical_json({
        "schema": "scorpion.paper-round-trip.v1", "authority": "PAPER_ONLY",
        "source_id": outcome.source_id, "account_ref": account,
        "trust_sha256": outcome.trust_sha256, "journal_sha256": outcome.journal_sha256,
        "outcome_export_sha256": outcome.export_sha256, "source_artifact_sha256": source_pin,
        "session_date": day, "opening_ts_utc": opening_receipt.completed_at,
        "closing_ts_utc": capture.started_at, "observed_through_ts_utc": capture.started_at,
        "collected_ts_utc": collected, "reviewed_ts_utc": None,
        "complete_account_activity": True, "no_nontrade_cash_movements": True,
        "opening_cash_usd": str(opening.cash), "closing_cash_usd": str(venue.cash),
        "opening_positions": [], "closing_positions": [],
        "suppressed_chase_feature_ids": sorted(suppressed),
        "exit_orders": sorted(exit_orders, key=lambda row: str(row["call_id"])), "fees": fees,
    }).encode()
    return source_raw, draft_raw, RoundTripDraftReceipt(
        source_pin, hashlib.sha256(draft_raw).hexdigest(), outcome.export_sha256,
        inputs.ledger_head, inputs.opening_pin, inputs.activity_pin, inputs.fee_pin,
        original_receipt.entry_orders, len(exit_orders), len(suppressed), venue.cash-opening.cash,
    )


def prepare_round_trip_draft(
    inputs: RoundTripDraftInputs, *, collected: datetime, source_output: Path, output: Path,
) -> RoundTripDraftReceipt:
    if source_output.resolve() == output.resolve() or source_output.exists() or output.exists():
        raise ValueError("round-trip output paths must be new and distinct")
    source_raw, draft_raw, receipt = _material(inputs, collected=collected)
    _private_write(source_output, source_raw)
    _private_write(output, draft_raw)
    return receipt


def verify_round_trip_draft(
    inputs: RoundTripDraftInputs, *, source: Path, source_pin: str,
    draft: Path, draft_pin: str, reviewed: Path, collector_signature: str, reviewer_signature: str,
) -> PaperRoundTripReport:
    source_raw = pinned_bytes(source, source_pin)
    data = _unique_json(source_raw)
    rebuilt_source, rebuilt_draft, receipt = _material(
        inputs, collected=_stamp(data.get("collected_ts_utc")),
    )
    if (
        rebuilt_source != source_raw or receipt.source_sha256 != source_pin
        or receipt.draft_sha256 != draft_pin
        or rebuilt_draft != pinned_bytes(draft, draft_pin)
    ):
        raise ValueError("round-trip frozen evidence differs from raw sources")
    raw = _bounded_bytes(reviewed)
    final = _unique_json(raw)
    original = _unique_json(rebuilt_draft)
    if (
        canonical_json({**final, "reviewed_ts_utc": None}) != canonical_json(original)
        or _stamp(final.get("reviewed_ts_utc")) < _stamp(original["collected_ts_utc"])
    ):
        raise ValueError("review modified frozen round-trip content")
    report = reconcile_paper_round_trips(
        inputs.admission, supplement_path=reviewed, source_artifact_path=source,
        collector_signature=collector_signature, reviewer_signature=reviewer_signature,
    )
    if report.round_trip_export_sha256 != hashlib.sha256(raw).hexdigest():
        raise ValueError("round-trip evidence changed during review admission")
    return report
