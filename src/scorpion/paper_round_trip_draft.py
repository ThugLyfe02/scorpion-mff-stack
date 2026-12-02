"""Compile fee-inclusive unsigned account round trips from verified artifacts.

Both pre-open and post-close archives are independent operator captures.
Explicit all-order fees and nontrade-cash attestation are required.
"""
from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .delivery import PaperDeliveryLedger, paper_money
from .execution_meta_labels import (
    PaperOutcomeAdmission,
    _bounded_bytes,
    _fields,
    _stamp,
    _unique_json,
)
from .paper_evidence_collector import (
    _private_write,
    prepare_outcome_draft,
    replay_venue_artifact,
    verify_reviewed_outcomes,
)
from .paper_source_normalization import normalize_fee_csv, pinned_bytes
from .paper_venue import load_paper_risk_policy
from .paper_worker import load_worker_authorization
from .provenance import canonical_json
from .reconciliation import PaperRoundTripReport, reconcile_paper_round_trips


@dataclass(frozen=True, slots=True)
class RoundTripDraftReceipt:
    source_sha256: str
    draft_sha256: str
    outcome_export_sha256: str
    opening_source_sha256: str
    closing_source_sha256: str
    all_order_fee_rows: int
    exits: int
    reconstructed_cash_usd: Decimal
    authority: str = "UNSIGNED_RESEARCH_DRAFT"
    authorizes_orders: bool = False
    authorizes_training: bool = False


def _material(
    admission: PaperOutcomeAdmission, *, outcome_draft: Path, outcome_draft_pin: str,
    opening_source: Path, opening_pin: str, activity_source: Path, activity_pin: str,
    fee_source: Path, audit: Path, worker_config: Path, worker_pin: str, risk_path: Path,
    ledger_path: Path, ledger_head: str,
) -> tuple[bytes, RoundTripDraftReceipt]:
    outcome = verify_reviewed_outcomes(
        admission, draft_path=outcome_draft, draft_pin=outcome_draft_pin,
    )
    auth = load_worker_authorization(worker_config, worker_pin)
    policy = load_paper_risk_policy(risk_path, auth.risk_pin)
    activity = _unique_json(pinned_bytes(activity_source, activity_pin))
    _fields(activity, {
        "schema", "authority", "account_ref", "session_date", "opening_source_sha256",
        "closing_source_sha256", "fee_source_sha256", "observed_through_ts_utc",
        "collected_ts_utc", "complete_account_activity", "no_nontrade_cash_movements",
    })
    fee_pin = activity["fee_source_sha256"]
    if (
        not isinstance(fee_pin, str)
        or activity["schema"] != "scorpion.paper-account-activity.v1"
        or activity["authority"] != "RESEARCH_ONLY"
        or activity["account_ref"] != outcome.account_ref
        or activity["session_date"] != policy.session_date.isoformat()
        or activity["opening_source_sha256"] != opening_pin
        or activity["closing_source_sha256"] != outcome.source_artifact_sha256
        or activity["complete_account_activity"] is not True
        or activity["no_nontrade_cash_movements"] is not True
        or len({opening_pin, activity_pin, fee_pin, outcome.source_artifact_sha256,
                outcome.journal_sha256, outcome.export_sha256}) != 6
    ):
        raise ValueError("round trip activity source scope")
    through, collected = (
        _stamp(activity["observed_through_ts_utc"]), _stamp(activity["collected_ts_utc"]),
    )
    opening, opened = replay_venue_artifact(
        opening_source, opening_pin, account=policy.account_id, day=policy.session_date,
        opening=True,
    )
    closing, closed = replay_venue_artifact(
        admission.source_artifact_path, outcome.source_artifact_sha256,
        account=policy.account_id, day=policy.session_date,
    )
    if (
        opening.blockers or closing.blockers or outcome.reviewed_ts_utc is None
        or not closing.completed_at <= through <= collected <= admission.as_of
        or collected < outcome.reviewed_ts_utc
    ):
        raise ValueError("round trip activity chronology or blockers")
    # Rebuild the entire entry draft from independently captured raw venue data,
    # sealed worker/source journals and the externally pinned final ledger.
    with tempfile.TemporaryDirectory(prefix="scorpion-roundtrip-") as tmp:
        rebuilt = prepare_outcome_draft(
            journal=admission.journal_path, audit_path=audit, worker_config=worker_config,
            worker_pin=worker_pin, risk_path=risk_path, ledger_path=ledger_path,
            ledger_head=ledger_head, trust_path=admission.trust_path,
            trust_pin=admission.expected_trust_sha256, source=admission.source_artifact_path,
            source_pin=outcome.source_artifact_sha256, output=Path(tmp)/"draft.json",
        )
        if rebuilt.draft_sha256 != outcome_draft_pin:
            raise ValueError("round trip entry draft does not reproduce")
    ledger = PaperDeliveryLedger(ledger_path, policy)
    extension = ledger.checkpoint_extension(anchor_sequence=0, anchor_head="0"*64)
    if extension["head"] != ledger_head:
        raise ValueError("round trip ledger changed")
    events = extension["events"]
    if not isinstance(events, list) or not events or events[0]["event_hash"] != auth.opening_head:
        raise ValueError("round trip opening ledger identity")
    initial = _unique_json(str(events[0]["payload_json"]).encode())
    if paper_money(initial["opening_cash"]) != opened.cash:
        raise ValueError("round trip opening cash differs from ledger")
    status = ledger.inspect_status(expected_head=ledger_head)
    fees = normalize_fee_csv(pinned_bytes(fee_source, fee_pin))
    if {row["venue_order_id"] for row in fees} != {order.venue_id for order in closed.orders}:
        raise ValueError("round trip all-order fee coverage")
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        cash = opened.cash
        cash += sum((
            fill.quantity*fill.price*(1 if fill.side == "sell" else -1) for fill in closed.fills
        ), Decimal(0))
        cash -= sum((
            paper_money(row["fees_usd"])-paper_money(row["rebates_usd"]) for row in fees
        ), Decimal(0))
        if cash != closed.cash:
            raise ValueError("round trip exact cash conservation failed")
    times = dict(closed.terminal_times)
    exits: list[dict[str, object]] = []
    for row in status.orders:
        req, obs = row.request, row.observation
        if obs is None or not obs.terminal:
            raise ValueError("round trip unresolved ledger")
        if not opening.completed_at <= obs.submitted <= obs.updated <= closing.started_at:
            raise ValueError("round trip order outside account capture window")
        if req.role != "EXIT":
            continue
        exits.append({
            "call_id": req.call_id, "ticker": req.symbol, "intent_seq": req.intent_seq,
            "venue_order_id": obs.venue_id, "requested_quantity": req.quantity,
            "state": obs.state, "submitted_ts_utc": obs.submitted,
            "terminal_ts_utc": times[obs.venue_id], "limit": str(req.limit),
            "asset_class": "EQUITY", "side": "SELL", "currency": "USD",
            "quantity_unit": "SHARES", "fills": [{
                "fill_id": fill.identity, "quantity": fill.quantity, "price": str(fill.price),
                "filled_ts_utc": fill.when,
            } for fill in closed.fills if fill.order_id == obs.venue_id],
        })
    initials = {label.call_id: label for label in outcome.labels if label.role == "INITIAL"}
    suppressed = [
        label.feature_sha256 for label in outcome.labels if label.role == "CHASE"
        and label.venue_order_id is None and label.call_id in initials
        and bool(initials[label.call_id].observed_fill_target)
    ]
    raw = canonical_json({
        "schema": "scorpion.paper-round-trip.v1", "authority": "PAPER_ONLY",
        "source_id": outcome.source_id, "account_ref": outcome.account_ref,
        "trust_sha256": outcome.trust_sha256, "journal_sha256": outcome.journal_sha256,
        "outcome_export_sha256": outcome.export_sha256, "source_artifact_sha256": activity_pin,
        "session_date": policy.session_date, "opening_ts_utc": opening.completed_at,
        "closing_ts_utc": closing.started_at, "observed_through_ts_utc": through,
        "collected_ts_utc": collected, "reviewed_ts_utc": None,
        "complete_account_activity": True, "no_nontrade_cash_movements": True,
        "opening_cash_usd": opened.cash, "closing_cash_usd": closed.cash,
        "opening_positions": [], "closing_positions": [],
        "suppressed_chase_feature_ids": sorted(suppressed),
        "exit_orders": exits, "fees": fees,
    }).encode()
    return raw, RoundTripDraftReceipt(
        activity_pin, hashlib.sha256(raw).hexdigest(), outcome.export_sha256,
        opening_pin, outcome.source_artifact_sha256, len(fees), len(exits), cash,
    )


def prepare_round_trip(
    admission: PaperOutcomeAdmission, *, output: Path, outcome_draft: Path, outcome_draft_pin: str,
    opening_source: Path, opening_pin: str, activity_source: Path, activity_pin: str,
    fee_source: Path, audit: Path, worker_config: Path, worker_pin: str, risk_path: Path,
    ledger_path: Path, ledger_head: str,
) -> RoundTripDraftReceipt:
    raw, receipt = _material(
        admission, outcome_draft=outcome_draft, outcome_draft_pin=outcome_draft_pin,
        opening_source=opening_source, opening_pin=opening_pin, activity_source=activity_source,
        activity_pin=activity_pin, fee_source=fee_source, audit=audit, worker_config=worker_config,
        worker_pin=worker_pin, risk_path=risk_path, ledger_path=ledger_path, ledger_head=ledger_head,
    )
    _private_write(output, raw)
    return receipt


def verify_round_trip(
    admission: PaperOutcomeAdmission, *, draft: Path, draft_pin: str, reviewed: Path,
    collector_signature: str, reviewer_signature: str, outcome_draft: Path, outcome_draft_pin: str,
    opening_source: Path, opening_pin: str, activity_source: Path, activity_pin: str,
    fee_source: Path, audit: Path, worker_config: Path, worker_pin: str, risk_path: Path,
    ledger_path: Path, ledger_head: str,
) -> PaperRoundTripReport:
    rebuilt, receipt = _material(
        admission, outcome_draft=outcome_draft, outcome_draft_pin=outcome_draft_pin,
        opening_source=opening_source, opening_pin=opening_pin, activity_source=activity_source,
        activity_pin=activity_pin, fee_source=fee_source, audit=audit, worker_config=worker_config,
        worker_pin=worker_pin, risk_path=risk_path, ledger_path=ledger_path, ledger_head=ledger_head,
    )
    if receipt.draft_sha256 != draft_pin or pinned_bytes(draft, draft_pin) != rebuilt:
        raise ValueError("round trip draft does not reproduce")
    final_raw = _bounded_bytes(reviewed)
    final = _unique_json(final_raw)
    if (
        canonical_json({**final, "reviewed_ts_utc": None}).encode() != rebuilt
        or _stamp(final.get("reviewed_ts_utc")) < _stamp(final.get("collected_ts_utc"))
    ):
        raise ValueError("round trip review changed frozen evidence")
    report = reconcile_paper_round_trips(
        admission, supplement_path=reviewed, source_artifact_path=activity_source,
        collector_signature=collector_signature, reviewer_signature=reviewer_signature,
    )
    if report.round_trip_export_sha256 != hashlib.sha256(final_raw).hexdigest():
        raise ValueError("round trip changed during verification")
    return report
