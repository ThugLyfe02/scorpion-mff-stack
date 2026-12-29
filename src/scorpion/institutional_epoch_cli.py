"""Private pinned-manifest interface for sealed capture epoch preservation."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import Any

from . import institutional_capture_epoch as epoch
from . import institutional_encrypted_backup as backup
from . import institutional_recovery_campaign as recovery
from .execution_meta_labels import _fields
from .institutional_capture_checkpoint import _private_directory
from .institutional_capture_spool import _object
from .institutional_evidence_vault import _read
from .market_intelligence_assets import digest
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash


def execute(manifest: dict[str, Any], as_of_ns: int) -> dict[str, Any]:
    base = {"schema", "authority"}
    if manifest.get("authority") != "RESEARCH_ONLY":
        raise ValueError("epoch manifest scope")
    schema = manifest["schema"]
    if schema == "scorpion.capture-epoch-preview-input.v1":
        _fields(manifest, base | {"journal", "policy", "policy_pin", "expected_head",
                                  "predecessor_seal_sha256"})
        payload = epoch.preview(Path(manifest["journal"]), manifest["policy"],
                                manifest["policy_pin"], manifest["expected_head"],
                                sealed_ns=as_of_ns,
                                predecessor=manifest["predecessor_seal_sha256"])
        report = {"schema": "scorpion.capture-epoch-preview.v1", "authority": "RESEARCH_ONLY",
                  "seal_payload": payload, "witness_signature_present": False,
                  "authorizes_orders": False}
        return {**report, "report_sha256": stable_hash(report)}
    keys = {"witness_key", "expected_seal"}
    if schema == "scorpion.capture-epoch-export-input.v1":
        _fields(manifest, base | keys | {"journal", "destination", "policy", "seal"})
        return epoch.export(Path(manifest["journal"]), Path(manifest["destination"]),
                            manifest["policy"], manifest["seal"],
                            expected_seal=manifest["expected_seal"],
                            witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
    if schema == "scorpion.capture-epoch-verify-input.v1":
        _fields(manifest, base | keys | {"archive"})
        return epoch.verify_archive(Path(manifest["archive"]),
                                    expected_seal=manifest["expected_seal"],
                                    witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
    if schema == "scorpion.capture-epoch-restore-input.v1":
        _fields(manifest, base | keys | {"archive", "destination"})
        return epoch.restore(Path(manifest["archive"]), Path(manifest["destination"]),
                             expected_seal=manifest["expected_seal"],
                             witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
    if schema == "scorpion.capture-epoch-encrypt-input.v1":
        _fields(manifest, base | keys | {"archive", "destination", "key_file"})
        return backup.encrypt(Path(manifest["archive"]), Path(manifest["destination"]),
                              Path(manifest["key_file"]), expected_seal=manifest["expected_seal"],
                              witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
    if schema in ("scorpion.capture-epoch-encrypted-verify-input.v1",
                  "scorpion.capture-epoch-encrypted-restore-input.v1"):
        required = base | keys | {"archive", "key_file", "expected_backup"}
        if schema == "scorpion.capture-epoch-encrypted-verify-input.v1":
            _fields(manifest, required)
            return backup.verify(Path(manifest["archive"]), Path(manifest["key_file"]),
                                 expected_backup=manifest["expected_backup"],
                                 expected_seal=manifest["expected_seal"],
                                 witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
        _fields(manifest, required | {"destination"})
        return backup.restore(Path(manifest["archive"]), Path(manifest["destination"]),
                              Path(manifest["key_file"]), expected_backup=manifest["expected_backup"],
                              expected_seal=manifest["expected_seal"],
                              witness_key=manifest["witness_key"], as_of_ns=as_of_ns)
    if schema == "scorpion.recovery-campaign-drill-input.v1":
        _fields(manifest, base | {"plan", "expected_plan", "issuer_key", "case_sha256",
                                  "archive", "destination", "key_file", "policy", "recovery_host"})
        return recovery.run(manifest["plan"], manifest["expected_plan"], manifest["issuer_key"],
                            manifest["case_sha256"], archive=Path(manifest["archive"]),
                            destination=Path(manifest["destination"]),
                            key_file=Path(manifest["key_file"]), policy=manifest["policy"],
                            recovery_host=manifest["recovery_host"])
    if schema == "scorpion.recovery-campaign-evaluate-input.v1":
        _fields(manifest, base | {"plan", "expected_plan", "issuer_key", "observations"})
        return recovery.evaluate(manifest["plan"], manifest["expected_plan"],
                                 manifest["issuer_key"], manifest["observations"],
                                 as_of_ns=as_of_ns)
    if schema == "scorpion.capture-epoch-chain-input.v1":
        _fields(manifest, base | {"archives", "expected_tip", "witness_key"})
        rows = manifest["archives"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= epoch.MAX_EPOCHS:
            raise ValueError("epoch archive roster")
        archives = []
        for row in rows:
            _fields(row, {"archive", "expected_seal"})
            archives.append((Path(row["archive"]), digest(row["expected_seal"])))
        return epoch.audit_chain(archives, witness_key=manifest["witness_key"],
                                 expected_tip=manifest["expected_tip"], as_of_ns=as_of_ns)
    raise ValueError("unknown epoch manifest")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--as-of-ns", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        _private_directory(args.out.parent)
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("epoch report already exists")
        raw = _read(args.manifest, 1 << 20, private=True)
        if hashlib.sha256(raw).hexdigest() != digest(args.manifest_sha256):
            raise ValueError("epoch manifest pin")
        manifest = _object(raw)
        if ("destination" in manifest
                and Path(manifest["destination"]).resolve() == args.out.resolve()):
            raise ValueError("epoch report and destination must differ")
        result = execute(manifest, args.as_of_ns)
        publish_private_artifact(args.out, canonical_json(result).encode(), limit=1 << 20)
        print(canonical_json({"status": "EPOCH_OPERATION_COMPLETE",
                              "report_sha256": result["report_sha256"],
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"EPOCH_REFUSED_OR_PUBLICATION_PENDING","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
