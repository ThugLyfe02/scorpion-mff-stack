"""Private, selective-disclosure diligence evidence. No order or promotion authority.

The operator reviews and signs an audience-specific release outside this module.
Leaves commit to fixed projections of byte-pinned reports, not arbitrary narratives.
A verifier proves inclusion and signature, not source authenticity or performance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex, _unique_json
from .hive_qualification import MODULES
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

_DOMAIN = b"scorpion.institutional-evidence.v1\x00"
_MAX_REPORTS = 256
_MAX_BYTES = 4 << 20
_MAX_VAULT = 2 << 20
_MARKET_KINDS = {
    "MARKET_STUDY_SYNTHETIC": "SYNTHETIC",
    "MARKET_STUDY_DECLARED_HISTORICAL": "DECLARED_HISTORICAL",
    "MARKET_STUDY_DECLARED_PROSPECTIVE": "DECLARED_PROSPECTIVE",
}
_KINDS = frozenset({"HIVE_SYNTHETIC", "PAPER_RUNTIME_SYNTHETIC", "HOST_READINESS",
                    *_MARKET_KINDS})
_AUTHORITY = "DILIGENCE_ONLY"
_HOST_CHECKS = frozenset({
    "broker_account", "broker_clock", "broker_stream", "flat_positions",
    "no_working_orders", "empty_history", "sqlite_wal_fix",
    "databento_catalog", "required_datasets_visible",
})


def _hash(tag: bytes, *parts: bytes) -> bytes:
    return hashlib.sha256(_DOMAIN + tag + b"\x00" + b"".join(parts)).digest()


def _stamp(value: object) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value,
    ):
        raise ValueError("canonical UTC timestamp required")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _count(value: object, *, minimum: int = 0, maximum: int = 100_000) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("bounded count required")
    return value


def _label(value: object) -> str:
    # Opaque audience token, not a tenant name, email, URL, or freeform claim.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("opaque identifier required")
    return value


def _read(path: Path, limit: int, *, private: bool = False) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        mode = os.fstat(handle.fileno())
        if not stat.S_ISREG(mode.st_mode):
            raise ValueError("regular file required")
        if private and (mode.st_mode & 0o077 or mode.st_uid != os.geteuid()):
            raise ValueError("private owner-only input required")
        raw = handle.read(limit+1)
    if not raw or len(raw) > limit:
        raise ValueError("input bound")
    return raw


def _bool(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("boolean required")
    return value


def _rows_passed(value: object) -> tuple[int, int]:
    if not isinstance(value, list) or not 1 <= len(value) <= 100_000:
        raise ValueError("evidence row bound")
    flags: list[bool] = []
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("evidence row")
        flags.append(_bool(row.get("passed")))
    return len(flags), sum(flags)


def _check_equivalent(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    # Runtime lab serializes Decimal equality as strings (e.g. 60.00 == 60).
    # Restrict numeric equivalence to finite, bounded, plain decimal text.
    if all(re.fullmatch(r"-?[0-9]{1,40}(?:\.[0-9]{1,40})?", x)
           for x in (actual, expected)):
        return Decimal(actual) == Decimal(expected)
    return False


def project(kind: str, report: dict[str, Any]) -> dict[str, object]:
    """Fixed public-safe facts. Unselected details, paths, names and balances are never copied.

    A digest and schema check identifies bytes; it does not authenticate a producer.
    HIVE and runtime aggregate counts are independently recomputed from report rows.
    """
    if kind == "HIVE_SYNTHETIC":
        if (report.get("schema"), report.get("authority"), report.get("external_readiness")) != (
            "hive-qualification-v1", "SYNTHETIC_REVIEW_ONLY", "NOT_TESTED",
        ):
            raise ValueError("wrong HIVE report scope")
        total, passed = _rows_passed(report.get("checks"))
        if (_count(report.get("total")), _count(report.get("passed")),
                _count(report.get("failed"))) != (total, passed, total-passed):
            raise ValueError("HIVE aggregate mismatch")
        rows = report["checks"]
        identities: set[tuple[str, str]] = set()
        for row in rows:
            fields = (row.get("module"), row.get("case"), row.get("expected"), row.get("observed"))
            if not all(isinstance(x, str) and 0 < len(x) <= 256 for x in fields):
                raise ValueError("HIVE row identity")
            identity = (fields[0], fields[1])
            if identity in identities or row["passed"] != (fields[2] == fields[3]):
                raise ValueError("HIVE duplicate or contradictory outcome")
            identities.add(identity)
        stripped = [{key: row[key] for key in ("module", "case", "expected", "observed")}
                    for row in rows]
        def hive_digest(material: object) -> str:
            return hashlib.sha256(json.dumps(
                material, sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest()
        if report.get("evidence_digest") != hive_digest(stripped):
            raise ValueError("HIVE internal digest mismatch")
        regressions = report.get("regression_ids")
        if not isinstance(regressions, (list, tuple)) or list(regressions) != [
            hive_digest([row]) for row, original in zip(stripped, rows, strict=True)
            if not original["passed"]
        ]:
            raise ValueError("HIVE regression roster mismatch")
        modules = report.get("modules")
        if not isinstance(modules, dict) or set(modules) != set(MODULES):
            raise ValueError("HIVE module roster mismatch")
        for module in MODULES:
            group = [row for row in rows if row["module"] == module]
            if not group or modules[module] != {
                "passed": sum(row["passed"] for row in group), "total": len(group),
            }:
                raise ValueError("HIVE module aggregate mismatch")
        if {row["module"] for row in rows} != set(MODULES):
            raise ValueError("HIVE unknown module")
        stage = "SYNTHETIC_ONLY"
    elif kind == "PAPER_RUNTIME_SYNTHETIC":
        if (report.get("schema"), report.get("authority"), report.get("synthetic_inputs")) != (
            "scorpion.paper-runtime-lab.v1", "OFFLINE_REHEARSAL_ONLY", True,
        ) or report.get("synthetic_inputs") is not True:
            raise ValueError("wrong paper lab scope")
        for key in ("authorizes_orders", "resume_authorized", "training_authorized",
                    "promotion_authorized", "certifies_deployment"):
            if report.get(key) is not False:
                raise ValueError("paper lab authority mismatch")
        if _count(report.get("network_calls")) != 0:
            raise ValueError("paper lab network activity")
        cases, case_passed = _rows_passed(report.get("cases"))
        schedules, schedule_passed = _rows_passed(report.get("stream_schedules"))
        for case in report["cases"]:
            checks, check_passed = _rows_passed(case.get("checks"))
            if case["passed"] != (checks == check_passed):
                raise ValueError("paper case aggregate mismatch")
            for check in case["checks"]:
                if (not isinstance(check.get("actual"), str)
                        or not isinstance(check.get("expected"), str)
                        or check["passed"] != _check_equivalent(check["actual"], check["expected"])):
                    raise ValueError("paper check contradiction")
        for row in report["stream_schedules"]:
            if row["passed"] != (_bool(row.get("expected_ready")) == _bool(row.get("actual_ready"))):
                raise ValueError("paper stream contradiction")
        total, passed = cases+schedules, case_passed+schedule_passed
        if _bool(report.get("passed")) != (passed == total):
            raise ValueError("paper aggregate mismatch")
        pin = report.get("evidence_sha256")
        _hex(pin, 32)
        if stable_hash({**report, "evidence_sha256": ""}) != pin:
            raise ValueError("paper report internal digest mismatch")
        stage = "SYNTHETIC_ONLY"
    elif kind == "HOST_READINESS":
        if (report.get("schema"), report.get("authority")) != (
            "scorpion.private-paper-host-readiness.v1", "READ_ONLY",
        ):
            raise ValueError("wrong host report scope")
        for key in ("authorizes_orders", "authorizes_download", "certifies_live_entitlement",
                    "certifies_independent_identity", "certifies_execution"):
            if report.get(key) is not False:
                raise ValueError("host report authority mismatch")
        rows = report.get("checks")
        if not isinstance(rows, dict) or set(rows) != _HOST_CHECKS:
            raise ValueError("host check roster mismatch")
        total, passed = len(rows), sum(_bool(value) for value in rows.values())
        if (_bool(report.get("opening_readiness_checks_passed")) != (passed == total)
                or report.get("blockers") != sorted(k for k, v in rows.items() if not v)):
            raise ValueError("host aggregate mismatch")
        stage = "READ_ONLY_PROVIDER_DIAGNOSTIC"
    elif kind in _MARKET_KINDS:
        # Lazy import because the research pipeline reuses the private file reader.
        from .market_intelligence_assets import verify_report

        verify_report(report)
        if report.get("data_class") != _MARKET_KINDS[kind]:
            raise ValueError("market source classification mismatch")
        rows = report["memory"]
        known = 0
        for row in rows:
            mark = row["baseline"]
            if mark["status"] == "QUOTE_MARK_ONLY":
                if type(mark["mark_bps"]) is not int or type(mark["mark_micro"]) is not int:
                    raise ValueError("market mark missing")
                known += 1
            elif mark["mark_bps"] is not None or mark["mark_micro"] is not None:
                raise ValueError("unknown market mark contradiction")
        return {"kind": kind, "stage": "QUOTE_MARK_COVERAGE_ONLY",
                "known": known, "total": len(rows),
                "status": "ALL_MARKS_KNOWN" if known == len(rows) else "MARKS_INCOMPLETE"}
    else:
        raise ValueError("unsupported evidence class")
    return {"kind": kind, "stage": stage, "passed": passed, "total": total,
            "status": "ALL_REPORTED_CHECKS_PASSED" if passed == total else "INCOMPLETE_OR_FAILED"}


def _public_claim(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("claim object required")
    if not isinstance(value.get("kind"), str) or value["kind"] not in _KINDS:
        raise ValueError("invalid claim class")
    if value["kind"] in _MARKET_KINDS:
        _fields(value, {"kind", "stage", "known", "total", "status", "source_commitment"})
        total = _count(value["total"], minimum=1, maximum=2000)
        known = _count(value["known"], maximum=total)
        if value["stage"] != "QUOTE_MARK_COVERAGE_ONLY" or value["status"] != (
            "ALL_MARKS_KNOWN" if known == total else "MARKS_INCOMPLETE"
        ):
            raise ValueError("market claim status mismatch")
        _hex(value["source_commitment"], 32)
        return value
    _fields(value, {"kind", "stage", "passed", "total", "status", "source_commitment"})
    stage = "READ_ONLY_PROVIDER_DIAGNOSTIC" if value["kind"] == "HOST_READINESS" else "SYNTHETIC_ONLY"
    total = _count(value["total"], minimum=1)
    passed = _count(value["passed"], maximum=total)
    if value["stage"] != stage or value["status"] != (
        "ALL_REPORTED_CHECKS_PASSED" if passed == total else "INCOMPLETE_OR_FAILED"
    ):
        raise ValueError("claim scope or status mismatch")
    _hex(value["source_commitment"], 32)
    return value


def _leaf(claim: object, salt: object) -> bytes:
    return _hash(b"leaf", _hex(salt, 32), canonical_json(_public_claim(claim)).encode())


def _tree(leaves: list[bytes]) -> list[list[bytes]]:
    if not 1 <= len(leaves) <= _MAX_REPORTS:
        raise ValueError("leaf bound")
    # Power-of-two padding uses a domain-separated empty commitment, not duplicated leaves.
    size = 1 << (len(leaves)-1).bit_length()
    levels = [leaves + [_hash(b"empty")] * (size-len(leaves))]
    while len(levels[-1]) > 1:
        prev = levels[-1]
        levels.append([_hash(b"node", prev[i], prev[i+1]) for i in range(0, len(prev), 2)])
    return levels


def _payload(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("release object required")
    _fields(value, {"schema", "authority", "audience", "sequence", "previous_release_sha256",
                    "issued_at", "expires_at", "root", "leaf_count", "approved_indices"})
    if (value["schema"], value["authority"]) != (
        "scorpion.institutional-release.v1", _AUTHORITY,
    ):
        raise ValueError("release scope mismatch")
    _label(value["audience"])
    sequence = _count(value["sequence"], minimum=1, maximum=1_000_000)
    if sequence == 1:
        if value["previous_release_sha256"] is not None:
            raise ValueError("unexpected genesis predecessor")
    else:
        _hex(value["previous_release_sha256"], 32)
    issued, expires = _stamp(value["issued_at"]), _stamp(value["expires_at"])
    if not timedelta(0) < expires-issued <= timedelta(days=30):
        raise ValueError("release lifetime bound")
    _hex(value["root"], 32)
    count = _count(value["leaf_count"], minimum=1, maximum=_MAX_REPORTS)
    approved = value["approved_indices"]
    if not isinstance(approved, list) or not approved:
        raise ValueError("approved roster required")
    indices = [_count(i, maximum=count-1) for i in approved]
    if indices != sorted(set(indices)):
        raise ValueError("approved roster not unique canonical")
    return value


def signing_bytes(payload: object) -> bytes:
    return _DOMAIN + b"release\x00" + canonical_json(_payload(payload)).encode()


def prepare(
    sources: list[tuple[str, Path, str]], *, audience: str, sequence: int,
    predecessor: str | None, issued_at: str, expires_at: str, approved: list[int],
) -> dict[str, Any]:
    """Build a private vault from exact report bytes. Random salts prevent guessing hidden leaves."""
    if not 1 <= len(sources) <= _MAX_REPORTS:
        raise ValueError("source bound")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    semantic: set[str] = set()
    total_bytes = 0
    for kind, path, digest in sources:
        _hex(digest, 32)
        if digest in seen:
            raise ValueError("duplicate source bytes")
        seen.add(digest)
        raw = _read(path, _MAX_BYTES, private=True)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("source pin mismatch")
        total_bytes += len(raw)
        if total_bytes > 32 << 20:
            raise ValueError("aggregate evidence byte bound")
        parsed = _unique_json(raw)
        semantic_pin = stable_hash(parsed)
        if semantic_pin in semantic:
            raise ValueError("duplicate canonical source")
        semantic.add(semantic_pin)
        claim = project(kind, parsed)
        source_salt = secrets.token_bytes(32)
        claim["source_commitment"] = _hash(b"source", source_salt, bytes.fromhex(digest)).hex()
        entries.append({"claim": claim, "salt": secrets.token_hex(32),
                        "source_salt": source_salt.hex(), "source_sha256": digest})
    levels = _tree([_leaf(row["claim"], row["salt"]) for row in entries])
    payload = _payload({
        "schema": "scorpion.institutional-release.v1", "authority": _AUTHORITY,
        "audience": audience, "sequence": sequence, "previous_release_sha256": predecessor,
        "issued_at": issued_at, "expires_at": expires_at, "root": levels[-1][0].hex(),
        "leaf_count": len(entries), "approved_indices": approved,
    })
    return {"schema": "scorpion.institutional-vault.v1", "release": payload, "entries": entries}


def audit_sources(vault: dict[str, Any], paths: list[Path]) -> dict[str, object]:
    """Independently reopen every source and recompute its projection before signing.

    This checks the entire private roster, including entries not approved for
    disclosure. It still does not establish upstream source custody.
    """
    _fields(vault, {"schema", "release", "entries"})
    if vault["schema"] != "scorpion.institutional-vault.v1":
        raise ValueError("vault schema")
    release = _payload(vault["release"])
    entries = vault["entries"]
    if not isinstance(entries, list):
        raise ValueError("source audit roster mismatch")
    if len(entries) != release["leaf_count"] or len(paths) != len(entries):
        raise ValueError("source audit count mismatch")
    leaves: list[bytes] = []
    seen: set[str] = set()
    semantic: set[str] = set()
    total_bytes = 0
    for row, path in zip(entries, paths, strict=True):
        _fields(row, {"claim", "salt", "source_salt", "source_sha256"})
        digest = _hex(row["source_sha256"], 32)
        raw = _read(path, _MAX_BYTES, private=True)
        total_bytes += len(raw)
        if total_bytes > 32 << 20 or hashlib.sha256(raw).digest() != digest:
            raise ValueError("source audit byte mismatch or bound")
        if row["source_sha256"] in seen:
            raise ValueError("source audit duplicate bytes")
        seen.add(row["source_sha256"])
        parsed = _unique_json(raw)
        semantic_pin = stable_hash(parsed)
        if semantic_pin in semantic:
            raise ValueError("source audit duplicate canonical source")
        semantic.add(semantic_pin)
        claim = _public_claim(row["claim"])
        expected = project(claim["kind"], parsed)
        expected["source_commitment"] = _hash(
            b"source", _hex(row["source_salt"], 32), digest,
        ).hex()
        if expected != claim:
            raise ValueError("source audit projection mismatch")
        leaves.append(_leaf(claim, row["salt"]))
    if _tree(leaves)[-1][0].hex() != release["root"]:
        raise ValueError("source audit root mismatch")
    return {"schema": "scorpion.institutional-source-audit.v1", "authority": _AUTHORITY,
            "release_sha256": stable_hash(release), "sources_recomputed": len(entries),
            "all_source_projections_match": True, "source_authenticity_verified": False,
            "authorizes_orders": False, "authorizes_promotion": False}


def _signed(payload: object, signature: object, key: bytes, *, audience: str,
            as_of: datetime, release_pin: str) -> dict[str, Any]:
    release = _payload(payload)
    _label(audience)
    _hex(release_pin, 32)
    if (as_of.utcoffset() is None or release["audience"] != audience
            or stable_hash(release) != release_pin
            or not _stamp(release["issued_at"]) <= as_of < _stamp(release["expires_at"])):
        raise ValueError("release audience, pin or freshness mismatch")
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(_hex(signature, 64), signing_bytes(release))
    except InvalidSignature:
        raise ValueError("release signature mismatch") from None
    return release


def disclose(
    vault: dict[str, Any], signature: str, key: bytes, *, audience: str,
    as_of: datetime, release_pin: str,
) -> dict[str, Any]:
    """Emit exactly the signed approved roster; no unsigned disclosure selection."""
    _fields(vault, {"schema", "release", "entries"})
    if vault["schema"] != "scorpion.institutional-vault.v1":
        raise ValueError("vault schema")
    release = _signed(vault["release"], signature, key, audience=audience,
                      as_of=as_of, release_pin=release_pin)
    entries = vault["entries"]
    if not isinstance(entries, list) or len(entries) != release["leaf_count"]:
        raise ValueError("vault roster mismatch")
    leaves = []
    seen: set[str] = set()
    for row in entries:
        _fields(row, {"claim", "salt", "source_salt", "source_sha256"})
        digest = _hex(row["source_sha256"], 32)
        salt = _hex(row["source_salt"], 32)
        claim = _public_claim(row["claim"])
        if (row["source_sha256"] in seen
                or _hash(b"source", salt, digest).hex() != claim["source_commitment"]):
            raise ValueError("vault source commitment mismatch")
        seen.add(row["source_sha256"])
        leaves.append(_leaf(claim, row["salt"]))
    levels = _tree(leaves)
    if levels[-1][0].hex() != release["root"]:
        raise ValueError("vault root mismatch")
    proofs = []
    for i in release["approved_indices"]:
        index = i
        siblings = []
        for level in levels[:-1]:
            siblings.append(level[index ^ 1].hex())
            index //= 2
        proofs.append({"index": i, "claim": entries[i]["claim"], "salt": entries[i]["salt"],
                       "siblings": siblings})
    return {"schema": "scorpion.institutional-disclosure.v1", "release": release,
            "signature": signature, "proofs": proofs}


def verify(
    package: dict[str, Any], key: bytes, *, audience: str, as_of: datetime,
    release_pin: str, prior_pin: str | None, prior_sequence: int,
) -> dict[str, object]:
    """Verify complete authorized disclosure, exact root and independently pinned succession."""
    _fields(package, {"schema", "release", "signature", "proofs"})
    if package["schema"] != "scorpion.institutional-disclosure.v1":
        raise ValueError("disclosure schema mismatch")
    release = _signed(package["release"], package["signature"], key, audience=audience,
                      as_of=as_of, release_pin=release_pin)
    if (release["previous_release_sha256"] != prior_pin
            or release["sequence"] != _count(prior_sequence, maximum=999_999)+1
            or (prior_sequence == 0) != (prior_pin is None)):
        raise ValueError("release succession mismatch")
    if prior_pin is not None:
        _hex(prior_pin, 32)
    proofs = package["proofs"]
    if not isinstance(proofs, list) or len(proofs) != len(release["approved_indices"]):
        raise ValueError("disclosure roster mismatch")
    depth = (release["leaf_count"]-1).bit_length()
    claims = []
    for expected, row in zip(release["approved_indices"], proofs, strict=True):
        _fields(row, {"index", "claim", "salt", "siblings"})
        index = _count(row["index"], maximum=release["leaf_count"]-1)
        siblings = row["siblings"]
        if index != expected or not isinstance(siblings, list) or len(siblings) != depth:
            raise ValueError("proof position or depth mismatch")
        node = _leaf(row["claim"], row["salt"])
        for sibling_hex in siblings:
            sibling = _hex(sibling_hex, 32)
            node = _hash(b"node", sibling, node) if index & 1 else _hash(b"node", node, sibling)
            index //= 2
        if node.hex() != release["root"]:
            raise ValueError("proof root mismatch")
        claims.append(_public_claim(row["claim"]))
    return {"schema": "scorpion.institutional-verification.v1", "authority": _AUTHORITY,
            "signature_and_inclusion_verified": True, "pinned_predecessor_link_verified": True,
            "source_authenticity_verified": False, "reviewer_independence_verified": False,
            "certifies_performance": False, "authorizes_orders": False,
            "authorizes_promotion": False, "authorizes_data_redistribution": False,
            "undisclosed_count": release["leaf_count"]-len(claims), "claims": claims}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = commands.add_parser("audit")
    a.add_argument("--vault", type=Path, required=True)
    a.add_argument("--source", type=Path, action="append", required=True)
    a.add_argument("--out", type=Path, required=True)
    d = commands.add_parser("disclose")
    d.add_argument("--vault", type=Path, required=True)
    d.add_argument("--signature", type=Path, required=True)
    v = commands.add_parser("verify")
    v.add_argument("--package", type=Path, required=True)
    v.add_argument("--prior-release-pin")
    v.add_argument("--prior-sequence", type=int, default=0)
    for sub in (d, v):
        sub.add_argument("--reviewer-public-key", required=True)
        sub.add_argument("--release-pin", required=True)
        sub.add_argument("--audience", required=True)
        sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            cfg = cast(dict[str, Any], _unique_json(_read(args.manifest, _MAX_VAULT, private=True)))
            _fields(cfg, {"audience", "sequence", "previous_release_sha256", "issued_at",
                          "expires_at", "approved_indices", "sources"})
            if not isinstance(cfg["sources"], list) or not 1 <= len(cfg["sources"]) <= _MAX_REPORTS:
                raise ValueError("source manifest bound")
            sources = []
            for row in cfg["sources"]:
                _fields(row, {"kind", "path", "sha256"})
                sources.append((row["kind"], Path(row["path"]), row["sha256"]))
            output = prepare(sources, audience=cfg["audience"], sequence=cfg["sequence"],
                             predecessor=cfg["previous_release_sha256"], issued_at=cfg["issued_at"],
                             expires_at=cfg["expires_at"], approved=cfg["approved_indices"])
        elif args.command == "audit":
            output = audit_sources(_unique_json(_read(args.vault, _MAX_VAULT, private=True)),
                                   args.source)
        else:
            key = _hex(args.reviewer_public_key, 32)
            now = datetime.now(UTC)
            if args.command == "disclose":
                signature = _read(args.signature, 256, private=True).decode("ascii").strip()
                output = disclose(_unique_json(_read(args.vault, _MAX_VAULT, private=True)),
                                  signature, key, audience=args.audience, as_of=now,
                                  release_pin=args.release_pin)
            else:
                output = verify(_unique_json(_read(args.package, _MAX_VAULT)), key,
                                audience=args.audience, as_of=now, release_pin=args.release_pin,
                                prior_pin=args.prior_release_pin, prior_sequence=args.prior_sequence)
        digest = publish_private_artifact(args.out, canonical_json(output).encode(), limit=_MAX_VAULT)
        print(canonical_json({"status": "ARTIFACT_WRITTEN", "sha256": digest,
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"EVIDENCE_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
