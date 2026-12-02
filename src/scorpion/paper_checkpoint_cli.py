"""Explicit operator commands for checkpoint custody and offline recovery."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path


def register_checkpoint_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    commands = {}
    for name in (
        "paper-custody-prepare", "paper-custody-verify", "paper-custody-upload",
        "paper-custody-witness-init", "paper-custody-witness-accept",
        "paper-custody-witness-serve", "paper-recovery-witness-audit",
    ):
        command = sub.add_parser(name)
        command.add_argument("--checkpoint-trust", type=Path, required=True)
        command.add_argument("--checkpoint-trust-sha256", required=True)
        commands[name] = command
    prepare = commands["paper-custody-prepare"]
    prepare.add_argument("--previous-receipt", type=Path)
    prepare.add_argument("--previous-receipt-sha256")
    prepare.add_argument("--out", type=Path, required=True)
    backup = sub.add_parser("paper-ledger-backup")
    backup.add_argument("--ledger-head", required=True)
    backup.add_argument("--out", type=Path, required=True)
    audit = commands["paper-recovery-witness-audit"]
    for command in (prepare, audit, backup):
        command.add_argument("--ledger", type=Path, required=True)
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--policy-sha256", required=True)
    for command in (commands["paper-custody-verify"], audit):
        command.add_argument("--receipt", type=Path, required=True)
        command.add_argument("--receipt-sha256", required=True)
    audit.add_argument("--source-artifact", type=Path)
    audit.add_argument("--source-sha256")
    for key in ("paper-custody-witness-init", "paper-custody-witness-accept",
                "paper-custody-witness-serve"):
        commands[key].add_argument("--witness-db", type=Path, required=True)
    for key in ("paper-custody-witness-accept", "paper-custody-witness-serve"):
        commands[key].add_argument("--witness-signing-key", type=Path, required=True)
    for key in ("paper-custody-witness-accept", "paper-custody-upload"):
        commands[key].add_argument("--request", type=Path, required=True)
        commands[key].add_argument("--request-sha256", required=True)
        commands[key].add_argument("--out", type=Path, required=True)
    upload = commands["paper-custody-upload"]
    upload.add_argument("--ca", type=Path, required=True)
    upload.add_argument("--client-certificate", type=Path, required=True)
    upload.add_argument("--client-key", type=Path, required=True)
    upload.add_argument("--authorize-checkpoint-upload", action="store_true", required=True)
    serve = commands["paper-custody-witness-serve"]
    serve.add_argument("--certificate", type=Path, required=True)
    serve.add_argument("--tls-private-key", type=Path, required=True)
    serve.add_argument("--client-ca", type=Path, required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8443)
    serve.add_argument("--authorize-witness-service", action="store_true", required=True)


def dispatch_checkpoint_command(args: argparse.Namespace) -> int | None:
    if not (args.command.startswith("paper-custody-") or args.command in {
        "paper-recovery-witness-audit", "paper-ledger-backup", "paper-storage-check",
    }):
        return None
    if args.command == "paper-storage-check":
        from .paper_storage_safety import paper_storage_runtime

        status = paper_storage_runtime()
        print(json.dumps({**asdict(status),
                          "upstream_wal_reset_fix_release": status.wal_reset_fix_known,
                          "certifies_deployment_storage": False, "authorizes_orders": False},
                         indent=2))
        return 0 if status.wal_reset_fix_known else 1
    try:
        from .execution_meta_labels import _bounded_bytes
        from .paper_artifact_io import publish_private_artifact
        from .paper_checkpoint import (
            MAX_CHECKPOINT_BYTES,
            MAX_RECEIPT_BYTES,
            PaperCheckpointWitness,
            consistent_ledger_backup,
            load_checkpoint_trust,
            load_witness_private_key,
            prepare_checkpoint,
            verify_witness_receipt,
        )
        from .paper_venue import load_paper_risk_policy

        if args.command == "paper-ledger-backup":
            digest = consistent_ledger_backup(
                ledger_path=args.ledger,
                policy=load_paper_risk_policy(args.policy, args.policy_sha256),
                expected_head=args.ledger_head, output=args.out,
            )
            print(json.dumps({"backup_sha256": digest, "resume_authorized": False}, indent=2))
            return 0
        trust = load_checkpoint_trust(args.checkpoint_trust, args.checkpoint_trust_sha256)
        now = datetime.now(UTC)
        if args.command == "paper-custody-prepare":
            previous = _bounded_bytes(args.previous_receipt, MAX_RECEIPT_BYTES) if (
                args.previous_receipt is not None
            ) else None
            raw = prepare_checkpoint(
                ledger_path=args.ledger,
                policy=load_paper_risk_policy(args.policy, args.policy_sha256), trust=trust,
                captured_at=now, previous_receipt=previous,
                previous_pin=args.previous_receipt_sha256,
            )
            digest = publish_private_artifact(args.out, raw, limit=MAX_CHECKPOINT_BYTES)
            print(json.dumps({"request_sha256": digest, "witnessed": False}, indent=2))
            return 0
        if args.command in {"paper-custody-verify", "paper-recovery-witness-audit"}:
            receipt = verify_witness_receipt(
                _bounded_bytes(args.receipt, MAX_RECEIPT_BYTES), trust,
                expected_pin=args.receipt_sha256, as_of=now,
            )
            if args.command == "paper-custody-verify":
                print(json.dumps(asdict(receipt), indent=2, default=str))
                return 0
            from .paper_recovery_audit import audit_paper_recovery

            policy = load_paper_risk_policy(args.policy, args.policy_sha256)
            if (policy.account_id, policy.session_date, policy.digest) != (
                trust.account_ref, trust.session_date, trust.risk_sha256,
            ):
                raise ValueError("witness recovery scope mismatch")
            report = audit_paper_recovery(
                ledger_path=args.ledger, policy=policy, anchor_sequence=receipt.sequence,
                anchor_head=receipt.ledger_head,
                source=args.source_artifact, source_pin=args.source_sha256,
            )
            print(json.dumps({"witness": asdict(receipt), "recovery": asdict(report)},
                             indent=2, default=str))
            return 1 if report.blockers else 0
        if args.command == "paper-custody-witness-init":
            PaperCheckpointWitness.initialize(args.witness_db, trust)
            print(json.dumps({"initialized": True, "authorizes_orders": False}))
            return 0
        if args.command == "paper-custody-witness-serve":
            from .paper_checkpoint_transport import serve_witness

            witness = PaperCheckpointWitness(
                args.witness_db, trust,
                load_witness_private_key(args.witness_signing_key),
            )
            serve_witness(
                witness, host=args.host, port=args.port, certificate=args.certificate,
                private_key=args.tls_private_key, client_ca=args.client_ca,
            )
            return 0
        raw = _bounded_bytes(args.request, MAX_CHECKPOINT_BYTES)
        if hashlib.sha256(raw).hexdigest() != args.request_sha256:
            raise ValueError("checkpoint request pin mismatch")
        if args.command == "paper-custody-witness-accept":
            witness = PaperCheckpointWitness(
                args.witness_db, trust,
                load_witness_private_key(args.witness_signing_key),
            )
            receipt_raw = witness.accept(raw, now=now)
        elif args.command == "paper-custody-upload":
            from .paper_checkpoint_transport import upload_checkpoint

            receipt_raw = upload_checkpoint(
                raw, trust=trust, ca=args.ca,
                client_certificate=args.client_certificate, client_key=args.client_key,
            )
        else:
            raise ValueError("unknown checkpoint command")
        publish_private_artifact(args.out, receipt_raw, limit=MAX_RECEIPT_BYTES)
        print(json.dumps(asdict(verify_witness_receipt(receipt_raw, trust)), indent=2, default=str))
        return 0
    except (ImportError, ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "reason": type(exc).__name__, "resume_authorized": False}))
        return 1
