"""Offline, source-recomputed assurance graph for one paper session.

Pins establish byte identity, not independent custody or vendor authenticity.
The graph explains exactly which checks were run and which prerequisites failed.
It cannot authorize execution, rearm, training or economic promotion.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import InvalidOperation
from pathlib import Path
from typing import cast

from .causal_features import PaperIntentFeatureRow, paper_features_from_records
from .config import FORWARD_RULES_SHA256, ForwardRules, load_forward_rules
from .delivery import (
    PaperDeliveryLedger,
    PaperOrderRecord,
    PaperRiskPolicy,
    paper_money,
    paper_quantity,
)
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .execution_model import strict_paper_schedule
from .paper_artifact_io import publish_private_artifact
from .paper_campaign_report import build_campaign_report
from .paper_checkpoint import (
    WitnessReceipt,
    consistent_ledger_backup,
    load_checkpoint_trust,
    verify_witness_receipt,
)
from .paper_evidence_collector import _verify_dispatch_prefixes, replay_venue_artifact
from .paper_recovery_audit import audit_paper_recovery
from .paper_venue import load_paper_risk_policy
from .paper_worker import WorkerAuthorization, load_worker_authorization
from .paper_worker_calibration import _coverage
from .provenance import canonical_json, stable_hash
from .session_calendar import session_hours
from .session_service import (
    MAX_PAPER_RECORD_BYTES,
    JournalError,
    journal_receipt_path,
    read_verified_paper_records,
)

_ROLES = (
    "risk_policy", "worker_authorization", "source_journal", "worker_audit",
    "venue_source", "checkpoint_trust", "checkpoint_receipt",
)
_LIMIT = 64 << 20
_TOTAL_LIMIT = 192 << 20
_ERRORS = (ValueError, OSError, sqlite3.Error, JournalError, InvalidOperation, KeyError, TypeError)


@dataclass(frozen=True, slots=True)
class AssuranceNode:
    name: str
    state: str
    depends_on: tuple[str, ...]
    findings: tuple[str, ...]
    artifact_sha256: str | None = None
    facts: tuple[tuple[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class NextEvidenceCheck:
    node: str
    state: str
    action: str
    downstream_checks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PaperAssuranceCase:
    case_sha256: str
    session_date: date
    account_ref: str
    ledger_head: str
    as_of: datetime
    nodes: tuple[AssuranceNode, ...]
    repair_frontier: tuple[NextEvidenceCheck, ...]
    status: str
    report_sha256: str
    schema: str = "scorpion.paper-assurance-report.v1"
    authority: str = "RECOVERY_REVIEW_ONLY"
    custody_independence_verified: bool = False
    vendor_authenticity_verified: bool = False
    certifies_economics: bool = False
    certifies_latency_slo: bool = False
    resume_authorized: bool = False
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_promotion: bool = False


def _pin(value: object) -> str:
    _hex(value, 32)
    return cast(str, value)


def _path(base: Path, value: object) -> Path:
    path = Path(_text(value))
    return path if path.is_absolute() else base / path


def _verify_prefix_continuity(
    journal: Path, records: tuple[dict[str, object], ...],
    orders: tuple[PaperOrderRecord, ...],
) -> None:
    """Check the exact durable prefix used by each reservation, not later rows."""
    required: dict[str, list[PaperOrderRecord]] = {}
    for order in orders:
        required.setdefault(order.request.prefix_sha256, []).append(order)
    digest = hashlib.sha256()
    interrupted = False
    latest_receipt = datetime.min.replace(tzinfo=UTC)
    latest_native = 0
    with journal.open("rb") as handle:
        for row in records:
            line = handle.readline(MAX_PAPER_RECORD_BYTES+1)
            if not line.endswith(b"\n") or len(line) > MAX_PAPER_RECORD_BYTES:
                raise ValueError("assurance dispatch prefix framing")
            digest.update(line)
            interrupted |= (
                row.get("kind") in ("session_end", "latch", "market_gap", "market_withdrawal")
                or row.get("reason") == "blocked:no_trade_latch"
                or row.get("action") == "blocked:conflicting_signal_create"
            )
            for field in ("ts_utc", "received_ts_utc"):
                if field in row:
                    latest_receipt = max(latest_receipt, _stamp(row[field]))
            for field in ("recv_wall_ns", "ts_event_ns"):
                native = row.get(field)
                if native is not None:
                    if type(native) is not int or native < 0:
                        raise ValueError("assurance invalid dispatch prefix native clock")
                    latest_native = max(latest_native, native)
            for order in required.pop(digest.hexdigest(), []):
                if interrupted or latest_receipt > order.dispatched_at:
                    raise ValueError("assurance dispatch prefix continuity or availability")
                cutoff = (int(order.dispatched_at.timestamp())*1_000_000_000
                          + order.dispatched_at.microsecond*1000)
                # Native wall receipts in all previous rows must also precede
                # the reservation; datetime precision must not move them backward.
                if latest_native > cutoff:
                    raise ValueError("assurance dispatch prefix native receipt after reservation")
    if required:
        raise ValueError("assurance dispatch prefix unavailable")


def _verify_order_validity(
    order: PaperOrderRecord, candidate: dict[str, object],
    feature: PaperIntentFeatureRow, hours: tuple[datetime, datetime], rules: ForwardRules,
) -> None:
    """Reconstruct validity from frozen source clocks rather than trusting ledger terms."""
    request = order.request
    schedule = strict_paper_schedule(
        _stamp(feature.features["source_ts_utc"]),
        _stamp(feature.features["received_ts_utc"]), rules,
        session_open=hours[0], session_close=hours[1],
    )
    if request.role == "EXIT":
        if (
            candidate.get("kind") != "conditional_exit_intent"
            or candidate.get("status") != "PAPER_INTENT_ONLY"
            or candidate.get("conditional_on") != "confirmed_entry_fill"
            or _stamp(candidate.get("scheduled_exit_ts_utc")) != schedule.exit_ts
            or request.created < schedule.exit_ts
        ):
            raise ValueError("assurance frozen exit schedule mismatch")
        deadline = min(schedule.exit_ts+timedelta(seconds=60), hours[1])
        admitted = min(deadline, request.created+timedelta(seconds=10))
    else:
        due = schedule.chase_ts if request.role == "CHASE" else schedule.entry_ts
        deadline = (min(schedule.chase_ts+timedelta(minutes=1), schedule.exit_ts)
                    if request.role == "CHASE" else schedule.chase_ts)
        declared = tuple(_stamp(candidate.get(key)) for key in (
            "scheduled_entry_ts_utc", "scheduled_chase_ts_utc", "scheduled_exit_ts_utc",
        ))
        if declared != (schedule.entry_ts, schedule.chase_ts, schedule.exit_ts) or (
            not due <= request.created <= due+timedelta(seconds=3)
        ):
            raise ValueError("assurance frozen entry schedule mismatch")
        quote_age = feature.features["quote_age_ns"]
        if type(quote_age) is not int or not 0 <= quote_age <= 3_000_000_000:
            raise ValueError("assurance original quote age invalid")
        admitted = min(deadline, request.created+timedelta(
            microseconds=(3_000_000_000-quote_age)//1000,
        ))
        if request.quantity*request.limit > rules.paper_notional_usd:
            raise ValueError("assurance frozen paper notional exceeded")
    if request.deadline != deadline or request.admit_until != admitted:
        raise ValueError("assurance original dispatch validity mismatch")
    if not (
        hours[0] <= request.created <= order.dispatched_at < deadline <= hours[1]
        and order.dispatched_at <= admitted
        and order.dispatched_at-request.created <= timedelta(seconds=10)
    ):
        raise ValueError("assurance reservation outside original validity")


def _frontier(nodes: tuple[AssuranceNode, ...]) -> tuple[NextEvidenceCheck, ...]:
    by_name = {node.name: node for node in nodes}
    actions = {
        "policy": "Resolve the account, session and frozen risk-policy scope.",
        "authorization": "Reconcile worker risk pin, opening head and approved exit roster.",
        "journal_seals": "Retain the original clean-close receipts and reconcile session clocks.",
        "ledger": "Preserve the ledger and WAL; reconcile the externally retained exact head.",
        "source_bindings": "Reconcile opening lineage, original intent bytes and exact order terms.",
        "operations": "Resolve every candidate disposition, reservation and shutdown blocker.",
        "custody": "Verify the separately retained receipt against the prospectively pinned key.",
        "venue": "Collect and review the complete scoped account/order/fill archive.",
        "reconciliation": (
            "Reconcile remaining order, inventory, cash and unwitnessed-suffix findings."
        ),
    }

    def descendants(name: str) -> tuple[str, ...]:
        found: set[str] = set()
        for node in nodes:
            if name in node.depends_on or found.intersection(node.depends_on):
                found.add(node.name)
        return tuple(sorted(found))

    rows = []
    for node in nodes:
        if node.state == "VERIFIED" or any(
            by_name[dependency].state != "VERIFIED" for dependency in node.depends_on
        ):
            continue
        action = actions.get(node.name, (
            "Supply the original artifact and independently retained SHA-256 pin; "
            "do not edit evidence to match a desired conclusion."
        ))
        rows.append(NextEvidenceCheck(node.name, node.state, action, descendants(node.name)))
    # Structural impact only. This is not expected alpha, statistical power or financial value.
    return tuple(sorted(rows, key=lambda row: (-len(row.downstream_checks), row.node)))


def build_assurance_case(
    *, case_path: Path, case_pin: str, as_of: datetime,
) -> PaperAssuranceCase:
    """Recompute from immutable private snapshots; never trust a supplied report.

    Journal sidecars are independently parsed and must match the pinned raw
    journal. SQLite's online backup API captures committed WAL state; the copy
    must reconstruct the exact retained head. Original inputs are never written.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None or as_of > datetime.now(UTC):
        raise ValueError("assurance as-of clock must be aware and not future")
    as_of = as_of.astimezone(UTC)
    raw = _bounded_bytes(case_path, 65536)
    if hashlib.sha256(raw).hexdigest() != _pin(case_pin):
        raise ValueError("assurance case pin mismatch")
    data = _unique_json(raw)
    _fields(data, {"schema", "authority", "session_date", "account_ref", "ledger", "artifacts"})
    if data["schema"] != "scorpion.paper-assurance-case.v1" or (
        data["authority"] != "RECOVERY_REVIEW_ONLY"
    ):
        raise ValueError("assurance case schema")
    day, account = date.fromisoformat(_text(data["session_date"])), _text(data["account_ref"])
    hours = session_hours(day)
    if hours is None or as_of < hours[1]:
        raise ValueError("assurance case requires a completed exchange session")
    ledger_spec, artifacts = data["ledger"], data["artifacts"]
    if not isinstance(ledger_spec, dict) or not isinstance(artifacts, dict):
        raise ValueError("assurance input map")
    _fields(ledger_spec, {"path", "head"})
    head = _pin(ledger_spec["head"])
    ledger_source = _path(case_path.parent, ledger_spec["path"])
    if set(artifacts) - set(_ROLES):
        raise ValueError("assurance unknown artifact role")
    specs: dict[str, tuple[Path, str]] = {}
    for role, spec in artifacts.items():
        if not isinstance(spec, dict):
            raise ValueError("assurance artifact descriptor")
        _fields(spec, {"path", "sha256"})
        specs[role] = (_path(case_path.parent, spec["path"]), _pin(spec["sha256"]))
    paths = [path.resolve() for path, _ in specs.values()]
    if len(set(paths)) != len(paths) or ledger_source.resolve() in paths:
        raise ValueError("assurance artifact roles must use distinct files")

    nodes: list[AssuranceNode] = []
    values: dict[str, object] = {}

    def check(
        name: str, dependencies: tuple[str, ...], action: Callable[[], object],
    ) -> object | None:
        failed = tuple(row.name for row in nodes if row.name in dependencies
                       and row.state != "VERIFIED")
        if failed:
            nodes.append(AssuranceNode(name, "BLOCKED", dependencies,
                                       tuple("prerequisite:" + item for item in failed)))
            return None
        try:
            result = action()
            findings = cast(tuple[str, ...], getattr(result, "blockers", ()))
            facts: tuple[tuple[str, object], ...] = ()
            if isinstance(result, dict):
                facts = tuple(sorted(result.items()))
            nodes.append(AssuranceNode(name, "BLOCKED" if findings else "VERIFIED",
                                       dependencies, findings, facts=facts))
            values[name] = result
            return result
        except _ERRORS as exc:
            nodes.append(AssuranceNode(name, "INVALID", dependencies,
                                       ("verification_failed:" + type(exc).__name__,)))
            return None

    with tempfile.TemporaryDirectory(prefix="scorpion-assurance-") as directory:
        root = Path(directory)
        snapshots: dict[str, Path] = {}
        total = 0
        for role in _ROLES:
            name = "input:" + role
            if role not in specs:
                nodes.append(AssuranceNode(name, "MISSING", (), ("original_not_supplied",)))
                continue
            path, pin = specs[role]
            try:
                content = _bounded_bytes(path, _LIMIT)
                total += len(content)
                if total > _TOTAL_LIMIT or not content:
                    raise ValueError("assurance aggregate input bound")
                if hashlib.sha256(content).hexdigest() != pin:
                    raise ValueError("assurance original pin mismatch")
                target = root / role
                publish_private_artifact(target, content, limit=_LIMIT)
                if role in {"source_journal", "worker_audit"}:
                    publish_private_artifact(journal_receipt_path(target), _bounded_bytes(
                        journal_receipt_path(path), 65536,
                    ), limit=65536)
                snapshots[role] = target
                nodes.append(AssuranceNode(name, "VERIFIED", (), (), pin))
            except _ERRORS as exc:
                nodes.append(AssuranceNode(name, "INVALID", (),
                                           ("original_or_seal_invalid:" + type(exc).__name__,), pin))

        def policy_check() -> PaperRiskPolicy:
            policy = load_paper_risk_policy(snapshots["risk_policy"], specs["risk_policy"][1])
            if (policy.account_id, policy.session_date) != (account, day):
                raise ValueError("assurance account/session scope mismatch")
            return policy

        check("policy", ("input:risk_policy",), policy_check)

        def authorization_check() -> object:
            auth = load_worker_authorization(snapshots["worker_authorization"],
                                             specs["worker_authorization"][1])
            policy = cast(PaperRiskPolicy, values["policy"])
            if auth.risk_pin != specs["risk_policy"][1] or (
                set(dict(auth.exit_limits)) != set(dict(policy.symbols_and_groups))
            ):
                raise ValueError("assurance authorization scope")
            return auth

        check("authorization", ("policy", "input:worker_authorization"), authorization_check)

        def journal_check() -> dict[str, object]:
            counts: dict[str, object] = {}
            for role in ("source_journal", "worker_audit"):
                _, records = read_verified_paper_records(snapshots[role])
                if not records:
                    raise ValueError("assurance empty journal")
                for row in records:
                    for field in ("ts_utc", "received_ts_utc"):
                        if field in row and _stamp(row[field]) > as_of:
                            raise ValueError("assurance future source evidence")
                    cutoff_ns = int(as_of.timestamp())*1_000_000_000 + as_of.microsecond*1000
                    for field in ("recv_wall_ns", "ts_event_ns"):
                        value = row.get(field)
                        if value is not None and (
                            type(value) is not int or not 0 <= value <= cutoff_ns
                        ):
                            raise ValueError("assurance native source clock after as-of")
                    event, received = row.get("ts_event_ns"), row.get("recv_wall_ns")
                    if isinstance(event, int) and isinstance(received, int) and event > received:
                        raise ValueError("assurance native source event after receipt")
                counts[role + "_records"] = len(records)
                if role == "source_journal" and (
                    records[0].get("kind") != "session_start"
                    or records[0].get("rules_sha256") != FORWARD_RULES_SHA256
                    or records[0].get("mode") != "PAPER"
                    or records[0].get("session_date") != day.isoformat()
                    or records[0].get("signal_ingress_enabled") is not True
                    or records[0].get("latch_armed") is not True
                    or records[0].get("market_capture_enabled") is not True
                    or records[0].get("market_dataset") != "XNAS.ITCH"
                    or records[0].get("market_schema") != "mbp-1"
                ):
                    raise ValueError("assurance frozen strategy scope")
            return counts

        check("journal_seals", ("input:source_journal", "input:worker_audit"), journal_check)
        ledger_copy = root / "ledger.db"

        def ledger_check() -> dict[str, object]:
            policy = cast(PaperRiskPolicy, values["policy"])
            backup_pin = consistent_ledger_backup(
                ledger_path=ledger_source, policy=policy, expected_head=head, output=ledger_copy,
            )
            state = PaperDeliveryLedger(ledger_copy, policy).inspect_status(expected_head=head)
            if any(order.dispatched_at > as_of or (
                order.observation is not None and order.observation.updated > as_of
            ) for order in state.orders):
                raise ValueError("assurance ledger observation after as-of")
            _, events = PaperDeliveryLedger(ledger_copy, policy).checkpoint_suffix()
            for event in events:
                payload_text = event["payload_json"]
                if not isinstance(payload_text, str) or len(payload_text.encode()) > 512 << 10:
                    raise ValueError("assurance ledger payload bound")
                payload = _unique_json(payload_text.encode())
                if "requested_at" in payload and _stamp(payload["requested_at"]) > as_of:
                    raise ValueError("assurance cancel after as-of")
            return {"events": state.events, "head": state.chain_sha256,
                    "snapshot_sha256": backup_pin, "orders": len(state.orders)}

        check("ledger", ("policy",), ledger_check)

        def source_bindings() -> dict[str, object]:
            policy = cast(PaperRiskPolicy, values["policy"])
            auth = cast(WorkerAuthorization, values["authorization"])
            state = PaperDeliveryLedger(ledger_copy, policy).inspect_lineage(
                anchor_sequence=1, anchor_head=auth.opening_head,
            )
            receipt, records = read_verified_paper_records(snapshots["source_journal"])
            _, audit = read_verified_paper_records(snapshots["worker_audit"])
            candidates, dispositions = _coverage(records, audit)
            evidence = paper_features_from_records(receipt, records)
            _verify_dispatch_prefixes(snapshots["source_journal"], evidence.journal_sha256,
                                      state.orders)
            _verify_prefix_continuity(snapshots["source_journal"], records, state.orders)
            features = {row.intent_seq: row for row in evidence.rows}
            if evidence.refusals or set(features) != {
                seq for seq, row in dispositions.items() if row["role"] != "EXIT"
            }:
                raise ValueError("assurance feature denominator mismatch")
            initials = {row.call_id: row for row in evidence.rows if row.role == "INITIAL"}
            rules = load_forward_rules()
            for order in state.orders:
                request = order.request
                candidate = candidates[request.intent_seq]
                if request.call_id != candidate.get("call_id") or (
                    request.role != dispositions[request.intent_seq].get("role")
                    or request.created != _stamp(candidate.get("ts_utc"))
                ):
                    raise ValueError("assurance logical order identity mismatch")
                feature = (initials[request.call_id] if request.role == "EXIT"
                           else features[request.intent_seq])
                _verify_order_validity(order, candidate, feature, hours, rules)
                if request.role == "EXIT":
                    if (
                        request.limit != dict(auth.exit_limits).get(request.symbol)
                        or request.intent_sha256 != stable_hash((
                            candidate, str(request.limit), request.quantity,
                        ))
                        or request.quantity > paper_quantity(candidate.get("quantity"),
                                                             positive=True)
                    ):
                        raise ValueError("assurance operator exit binding mismatch")
                else:
                    feature = features[request.intent_seq]
                    if (
                        (request.call_id, request.symbol, request.role)
                        != (feature.call_id, feature.ticker, feature.role)
                        or feature.rules_sha256 != FORWARD_RULES_SHA256
                        or request.intent_sha256 != stable_hash((
                            records[feature.decision_seq-1], candidate,
                        ))
                        or request.quantity != feature.features["quantity"]
                        or request.limit != paper_money(feature.features["limit"], positive=True)
                    ):
                        raise ValueError("assurance original entry binding mismatch")
            return {"bound_orders": len(state.orders), "opening_head": auth.opening_head,
                    "candidates": len(candidates)}

        check("source_bindings", ("authorization", "journal_seals", "ledger"), source_bindings)
        check("operations", ("source_bindings",), lambda:
              build_campaign_report(
                  journal=snapshots["source_journal"], audit_path=snapshots["worker_audit"],
                  worker_config=snapshots["worker_authorization"],
                  worker_pin=specs["worker_authorization"][1], risk_path=snapshots["risk_policy"],
                  ledger_path=ledger_copy, ledger_head=head,
              ))

        def custody_check() -> WitnessReceipt:
            trust = load_checkpoint_trust(snapshots["checkpoint_trust"],
                                           specs["checkpoint_trust"][1])
            policy = cast(PaperRiskPolicy, values["policy"])
            if (trust.account_ref, trust.session_date, trust.risk_sha256) != (
                account, day, policy.digest,
            ):
                raise ValueError("assurance witness scope mismatch")
            receipt = verify_witness_receipt(
                _bounded_bytes(snapshots["checkpoint_receipt"], 8192), trust,
                expected_pin=specs["checkpoint_receipt"][1], as_of=as_of,
            )
            PaperDeliveryLedger(ledger_copy, policy).inspect_lineage(
                anchor_sequence=receipt.sequence, anchor_head=receipt.ledger_head,
            )
            return receipt

        check("custody", ("ledger", "input:checkpoint_trust", "input:checkpoint_receipt"),
              custody_check)

        def venue_check() -> object:
            receipt, _ = replay_venue_artifact(
                snapshots["venue_source"], specs["venue_source"][1], account=account, day=day,
            )
            if receipt.completed_at > as_of:
                raise ValueError("assurance venue capture after as-of")
            return receipt

        check("venue", ("policy", "input:venue_source"), venue_check)

        def reconcile() -> object:
            receipt = cast(WitnessReceipt, values["custody"])
            return audit_paper_recovery(
                ledger_path=ledger_copy, policy=cast(PaperRiskPolicy, values["policy"]),
                anchor_sequence=receipt.sequence, anchor_head=receipt.ledger_head,
                source=snapshots["venue_source"], source_pin=specs["venue_source"][1],
            )

        check("reconciliation", ("ledger", "custody", "venue", "operations"), reconcile)

    verified = tuple(nodes)
    frontier = _frontier(verified)
    status = "EVIDENCE_LINKS_CHECKED" if not frontier else "REVIEW_REQUIRED"
    fields = (case_pin, day, account, head, as_of, verified, frontier, status)
    return PaperAssuranceCase(*fields, stable_hash(("paper-assurance-report-v1", fields)))


def register_assurance_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    command = sub.add_parser("paper-assurance-case")
    command.add_argument("--case", type=Path, required=True)
    command.add_argument("--case-sha256", required=True)
    command.add_argument("--as-of", required=True)
    command.add_argument("--out", type=Path)


def run_assurance_command(args: argparse.Namespace) -> int | None:
    if args.command != "paper-assurance-case":
        return None
    try:
        report = build_assurance_case(
            case_path=args.case, case_pin=args.case_sha256, as_of=_stamp(args.as_of),
        )
        if args.out is not None:
            publish_private_artifact(args.out, canonical_json(report).encode())
        print(json.dumps(asdict(report), indent=2, default=str))
        return 0 if report.status == "EVIDENCE_LINKS_CHECKED" else 1
    except _ERRORS as exc:
        print(json.dumps({"ok": False, "reason": type(exc).__name__,
                          "authorizes_orders": False, "resume_authorized": False}))
        return 1
