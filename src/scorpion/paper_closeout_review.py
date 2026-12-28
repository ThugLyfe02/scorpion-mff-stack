"""Independently replay a private venue capture against a witnessed sealed ledger."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

from .delivery import PaperAccountSnapshot, PaperDeliveryLedger
from .paper_artifact_io import publish_private_artifact
from .paper_campaign_report import build_campaign_report
from .paper_checkpoint_witness import verify_receipt
from .paper_evidence_collector import replay_venue_artifact
from .paper_release_checks import exact_revision, read_pinned
from .paper_venue import load_paper_risk_policy
from .paper_worker import load_worker_authorization
from .provenance import canonical_json


def closeout(
    *, journal: Path, audit: Path, worker: Path, worker_pin: str,
    risk_path: Path, ledger_path: Path, ledger_head: str,
    capture: Path, capture_pin: str, checkpoint: Path, checkpoint_pin: str,
    witness_public_key: bytes, revision: str, now: datetime,
) -> dict[str, object]:
    exact_revision(revision)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("closeout requires aware clock")
    authorization = load_worker_authorization(worker, worker_pin)
    policy = load_paper_risk_policy(risk_path, authorization.risk_pin)
    operations = build_campaign_report(
        journal=journal, audit_path=audit, worker_config=worker, worker_pin=worker_pin,
        risk_path=risk_path, ledger_path=ledger_path, ledger_head=ledger_head,
    )
    witness = verify_receipt(read_pinned(checkpoint, checkpoint_pin),
                             public_key=witness_public_key, policy=policy)
    source, view = replay_venue_artifact(
        capture, capture_pin, account=policy.account_id, day=policy.session_date,
    )
    snapshot = PaperAccountSnapshot(
        policy.account_id, source.completed_at, view.cash, view.buying_power,
        view.orders, view.positions, capture_pin, view.blocked,
    )
    ledger = PaperDeliveryLedger(ledger_path, policy)
    state = ledger.inspect_snapshot(snapshot, expected_head=ledger_head)
    blockers = set(operations.blockers) | set(state.blockers) | set(source.blockers)
    # No-dispatch sessions remain visible but cannot prove an order lifecycle.
    blockers.discard("no_dispatch_observations")
    if (
        witness.head != ledger_head or witness.sequence != state.events
        or witness.accepted_at > now or source.completed_at > now
    ):
        blockers.add("closeout_checkpoint_scope_or_clock")
    if state.cash_residual_usd != Decimal(0):
        blockers.add("unexplained_cash_residual_requires_fee_reconciliation")
    if state.expected_positions or view.positions or state.pending_sell_quantities:
        blockers.add("closeout_inventory_not_flat")
    if any(row.observation is None or not row.observation.terminal for row in state.orders):
        blockers.add("closeout_nonterminal_order")
    # Match individual fill activities to terminal venue totals; a broker
    # average is not a substitute for actual fill activity.
    by_order = {row.venue_id: row for row in view.orders}
    quantities: dict[str, int] = defaultdict(int)
    notionals: dict[str, Decimal] = defaultdict(Decimal)
    seen: set[str] = set()
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        for fill in view.fills:
            order = by_order.get(fill.order_id)
            if (
                fill.identity in seen or order is None or fill.symbol != order.symbol
                or fill.side != order.side
            ):
                blockers.add("closeout_fill_identity_mismatch")
                continue
            seen.add(fill.identity)
            quantities[fill.order_id] += fill.quantity
            notionals[fill.order_id] += fill.price * fill.quantity
        for key, order in by_order.items():
            if quantities[key] != order.filled:
                blockers.add("closeout_fill_quantity_mismatch")
            # Provider average prices may be rounded; demand exact equality for
            # qualification, and escalate differences rather than invent fees.
            if notionals[key] != order.notional:
                blockers.add("closeout_fill_notional_mismatch")
    buys = sum(row.filled for row in view.orders if row.side == "buy")
    sells = sum(row.filled for row in view.orders if row.side == "sell")
    if operations.dispatch_reservations != len(state.orders):
        blockers.add("closeout_dispatch_coverage")
    if buys != sells:
        blockers.add("closeout_unmatched_inventory")
    # Verify the head again after replay. This does not lock an active writer;
    # operators must stop and seal the campaign before closeout.
    ledger.inspect_status(expected_head=ledger_head)
    lifecycle = bool(buys and sells and not blockers)
    status = ("BLOCKED" if blockers else
              "RECONCILED_ROUND_TRIP" if lifecycle else "RECONCILED_NO_ROUND_TRIP")
    return {
        "schema": "scorpion.paper-closeout-review.v1",
        "authority": "REVIEW_ONLY",
        "status": status,
        "revision": revision,
        "session_date": policy.session_date.isoformat(),
        "account_id": policy.account_id,
        "policy_sha256": policy.digest,
        "ledger_head": ledger_head,
        "checkpoint_sha256": checkpoint_pin,
        "capture_sha256": capture_pin,
        "journal_sha256": operations.journal_sha256,
        "audit_sha256": operations.audit_sha256,
        "reviewed_at": now,
        "captured_at": source.completed_at,
        "candidates": operations.candidates,
        "orders": len(state.orders),
        "fill_activities": len(view.fills),
        "buy_quantity": buys,
        "sell_quantity": sells,
        "cash_residual_usd": state.cash_residual_usd,
        "blockers": sorted(blockers),
        "round_trip_observed": lifecycle,
        "certifies_capture_origin": False,
        "certifies_independent_custody": False,
        "certifies_profitability": False,
        "authorizes_orders": False,
        "authorizes_live_orders": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("journal", "audit", "worker", "risk", "ledger", "capture", "checkpoint", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("worker-pin", "ledger-head", "capture-pin", "checkpoint-pin",
                 "witness-public-key", "revision"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        key = bytes.fromhex(args.witness_public_key)
        if len(key) != 32:
            raise ValueError("witness key length")
        report = closeout(
            journal=args.journal, audit=args.audit, worker=args.worker,
            worker_pin=args.worker_pin, risk_path=args.risk, ledger_path=args.ledger,
            ledger_head=args.ledger_head, capture=args.capture, capture_pin=args.capture_pin,
            checkpoint=args.checkpoint, checkpoint_pin=args.checkpoint_pin,
            witness_public_key=key, revision=args.revision, now=datetime.now(UTC),
        )
        publish_private_artifact(args.out, canonical_json(report).encode())
    except (OSError, ValueError, TypeError, KeyError):
        print('{"status":"BLOCKED","reason":"invalid_or_missing_evidence","authorizes_orders":false}')
        return 1
    print(canonical_json(report))
    return int(report["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
