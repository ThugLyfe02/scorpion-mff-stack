"""Precommitted, independently attested encrypted recovery qualification.

All outcomes (including missing and negative controls) remain in the denominator.
Host identities and clocks are declarations, not remote attestation. No order,
model promotion, deletion, redistribution, or production readiness authority.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_encrypted_backup as backup
from .execution_meta_labels import _fields, _hex
from .institutional_capture_checkpoint import _private_directory
from .institutional_capture_spool import verify as verify_journal
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

PLAN = "scorpion.recovery-campaign-plan.v1"
OBSERVATION = "scorpion.recovery-campaign-observation.v1"
MAX_CASES = 32
MAX_WINDOW_NS = 7 * 24 * 3600 * 10**9
MAX_DURATION_NS = 3600 * 10**9
MODES = {"RECOVER", "REJECT_WRONG_CIPHERTEXT_PIN"}
CASE_FIELDS = {"mode", "backup_sha256", "seal_sha256", "witness_key",
               "backup_report_sha256", "epoch_report_sha256", "admission_sha256",
               "source_host_sha256", "recovery_host_sha256", "max_elapsed_ns"}


def signing_bytes(role: str, payload: dict[str, Any]) -> bytes:
    if role not in ("issuer", "observer"):
        raise ValueError("recovery role")
    return b"scorpion.recovery-campaign.v1\0"+role.encode()+b"\0"+canonical_json(payload).encode()


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("recovery object required")
    return value


def _signed(envelope: dict[str, Any], role: str, key: str) -> dict[str, Any]:
    _fields(envelope, {"payload", "signature"})
    payload = _object(envelope["payload"])
    try:
        Ed25519PublicKey.from_public_bytes(_hex(key, 32)).verify(
            _hex(envelope["signature"], 64), signing_bytes(role, payload))
    except InvalidSignature as exc:
        raise ValueError("recovery campaign signature") from exc
    return payload


def _plan(envelope: dict[str, Any], expected_plan: str, issuer_key: str,
          as_of_ns: int) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    integer(as_of_ns, 1, MAX_NS)
    if stable_hash(envelope) != digest(expected_plan):
        raise ValueError("external recovery plan pin mismatch")
    p = _signed(envelope, "issuer", issuer_key)
    _fields(p, {"schema", "authority", "nonce_sha256", "issued_ns", "expires_ns",
                "observer_key", "cases"})
    if (p["schema"], p["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("recovery campaign scope")
    digest(p["nonce_sha256"])
    issued = integer(p["issued_ns"], 1, as_of_ns)
    integer(p["expires_ns"], issued+1, min(MAX_NS, issued+MAX_WINDOW_NS))
    observer = _hex(p["observer_key"], 32)
    if observer == _hex(issuer_key, 32):
        raise ValueError("distinct recovery issuer and observer required")
    rows = p["cases"]
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_CASES:
        raise ValueError("recovery roster bound")
    cases: dict[str, dict[str, Any]] = {}
    pairs: dict[str, tuple[dict[str, Any], set[str]]] = {}
    seals: set[str] = set()
    for row in rows:
        case = _object(row)
        _fields(case, CASE_FIELDS)
        mode = case["mode"]
        if mode not in MODES:
            raise ValueError("recovery case mode")
        for field in CASE_FIELDS - {"mode", "witness_key", "max_elapsed_ns"}:
            digest(case[field])
        if case["source_host_sha256"] == case["recovery_host_sha256"]:
            raise ValueError("distinct declared recovery host required")
        witness = _hex(case["witness_key"], 32)
        if witness in (observer, _hex(issuer_key, 32)):
            raise ValueError("distinct recovery witness required")
        integer(case["max_elapsed_ns"], 1, MAX_DURATION_NS)
        pin = stable_hash(case)
        if pin in cases:
            raise ValueError("duplicate recovery case")
        cases[pin] = case
        common = {k: v for k, v in case.items() if k not in ("mode", "max_elapsed_ns")}
        backup_pin = case["backup_sha256"]
        if backup_pin not in pairs:
            if case["seal_sha256"] in seals:
                raise ValueError("duplicate recovery epoch under different backup")
            seals.add(case["seal_sha256"])
            pairs[backup_pin] = (common, set())
        registered, modes = pairs[backup_pin]
        if common != registered or mode in modes:
            raise ValueError("inconsistent recovery control pair")
        modes.add(mode)
    if any(modes != MODES for _, modes in pairs.values()):
        raise ValueError("each backup requires both recovery and negative control")
    return p, cases


def _wrong_pin(pin: str) -> str:
    return ("1" if pin[0] == "0" else "0")+pin[1:]


def _assert_report(result: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    receipt = _object(result["epoch_verification"])
    if (result["backup_sha256"], result["report_sha256"], receipt["seal_sha256"],
            receipt["report_sha256"],
            receipt["admission_sha256"]) != (
            case["backup_sha256"], case["backup_report_sha256"], case["seal_sha256"],
            case["epoch_report_sha256"],
            case["admission_sha256"]):
        raise ValueError("recovery evidence differs from plan")
    return receipt


def run(envelope: dict[str, Any], expected_plan: str, issuer_key: str, case_id: str, *,
        archive: Path, destination: Path, key_file: Path, policy: dict[str, Any],
        recovery_host: str) -> dict[str, Any]:
    """Execute one bounded case with real local wall and monotonic clocks.

    The wrong-pin control first verifies the intact backup, then exercises
    actual restore refusal and verifies no destination was published.
    """
    started = time.time_ns()
    p, cases = _plan(envelope, expected_plan, issuer_key, started)
    if started > p["expires_ns"]:
        raise ValueError("recovery campaign expired")
    case = cases.get(digest(case_id))
    if case is None or digest(recovery_host) != case["recovery_host_sha256"]:
        raise ValueError("unregistered recovery case or host")
    _private_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("recovery destination exists")
    roles = {_hex(issuer_key, 32), _hex(p["observer_key"], 32), _hex(case["witness_key"], 32)}
    if roles.intersection({_hex(policy["producer_key"], 32), _hex(policy["reviewer_key"], 32)}):
        raise ValueError("capture and recovery roles must be distinct")
    clock = time.monotonic_ns()
    outcome = "FAILED_OR_INDETERMINATE"
    evidence: str | None = None
    reopened: str | None = None
    try:
        options: dict[str, Any] = {"expected_seal": case["seal_sha256"],
                                   "witness_key": case["witness_key"], "as_of_ns": started}
        result = backup.verify(archive, key_file, expected_backup=case["backup_sha256"], **options)
        receipt = _assert_report(result, case)
        if stable_hash(policy) != receipt["policy_sha256"]:
            raise ValueError("recovery policy substitution")
        evidence = result["report_sha256"]
        if case["mode"] == "RECOVER":
            restored = backup.restore(archive, destination, key_file,
                                      expected_backup=case["backup_sha256"], **options)
            if restored != result:
                raise ValueError("recovery restore differs from verification")
            actual = verify_journal(destination, policy, receipt["policy_sha256"],
                                    receipt["capture_head"], receipt["sealed_ns"])
            if actual["report_sha256"] != case["admission_sha256"]:
                raise ValueError("reopened journal differs from pinned admission")
            reopened = actual["report_sha256"]
            outcome = "RECOVERED_AND_REOPENED"
        else:
            try:
                backup.restore(archive, destination, key_file,
                               expected_backup=_wrong_pin(case["backup_sha256"]), **options)
            except ValueError as exc:
                if str(exc) != "external encrypted backup digest mismatch":
                    raise
                if destination.exists() or destination.is_symlink():
                    raise ValueError("negative control published a destination") from exc
                outcome = "EXPECTED_PIN_REJECTION"
    except (ValueError, OSError, TypeError, KeyError, RuntimeError, sqlite3.Error):
        # Exceptions are not public; a partially published destination remains
        # for independent inspection. Never retry or delete evidence implicitly.
        outcome = "FAILED_OR_INDETERMINATE"
    elapsed = time.monotonic_ns()-clock
    finished = time.time_ns()
    report = {"schema": OBSERVATION, "authority": "RESEARCH_ONLY",
              "plan_sha256": expected_plan, "case_sha256": case_id,
              "host_sha256": recovery_host, "started_ns": started, "finished_ns": finished,
              "elapsed_ns": elapsed, "outcome": outcome, "backup_report_sha256": evidence,
              "reopened_admission_sha256": reopened,
              "destination_present": destination.exists() or destination.is_symlink(),
              "authorizes_orders": False}
    return {**report, "report_sha256": stable_hash(report)}


def evaluate(envelope: dict[str, Any], expected_plan: str, issuer_key: str,
             observations: list[dict[str, Any]], *, as_of_ns: int) -> dict[str, Any]:
    """Verify observer signatures and adjudicate the entire precommitted roster."""
    plan, cases = _plan(envelope, expected_plan, issuer_key, as_of_ns)
    if not isinstance(observations, list) or len(observations) > len(cases):
        raise ValueError("recovery observation roster bound")
    seen: dict[str, dict[str, Any]] = {}
    for signed in observations:
        report = _signed(signed, "observer", plan["observer_key"])
        _fields(report, {"schema", "authority", "plan_sha256", "case_sha256", "host_sha256",
                         "started_ns", "finished_ns", "elapsed_ns", "outcome",
                         "backup_report_sha256", "reopened_admission_sha256",
                         "destination_present", "authorizes_orders", "report_sha256"})
        if (report["schema"], report["authority"], report["plan_sha256"],
                report["authorizes_orders"]) != (OBSERVATION, "RESEARCH_ONLY", expected_plan, False):
            raise ValueError("recovery observation scope")
        if report["authorizes_orders"] is not False:
            raise ValueError("recovery observation authority")
        if stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != digest(
                report["report_sha256"]):
            raise ValueError("recovery observation digest")
        identity = digest(report["case_sha256"])
        if identity not in cases or identity in seen:
            raise ValueError("unknown or duplicate recovery observation")
        case = cases[identity]
        if report["host_sha256"] != case["recovery_host_sha256"]:
            raise ValueError("recovery observation host")
        integer(report["started_ns"], plan["issued_ns"], as_of_ns)
        integer(report["finished_ns"], 1, as_of_ns)
        integer(report["elapsed_ns"], 0, MAX_NS)
        if type(report["destination_present"]) is not bool:
            raise ValueError("recovery destination state")
        for field in ("backup_report_sha256", "reopened_admission_sha256"):
            if report[field] is not None:
                digest(report[field])
        if report["outcome"] not in {"RECOVERED_AND_REOPENED", "EXPECTED_PIN_REJECTION",
                                     "FAILED_OR_INDETERMINATE"}:
            raise ValueError("recovery outcome")
        # Clock regression and late completions are retained as failures.
        seen[identity] = report
    rows = []
    for identity, case in sorted(cases.items()):
        observation = seen.get(identity)
        flags = []
        if observation is None:
            flags.append("MISSING_OBSERVATION")
        else:
            expected_outcome = ("RECOVERED_AND_REOPENED" if case["mode"] == "RECOVER"
                                else "EXPECTED_PIN_REJECTION")
            if (observation["started_ns"] > observation["finished_ns"]
                    or observation["finished_ns"] > plan["expires_ns"]):
                flags.append("CLOCK_OR_DEADLINE")
            if observation["elapsed_ns"] > case["max_elapsed_ns"]:
                flags.append("RESTORE_BUDGET_EXCEEDED")
            if (observation["outcome"] != expected_outcome
                    or observation["backup_report_sha256"] != case["backup_report_sha256"]):
                flags.append("OUTCOME_NOT_DEMONSTRATED")
            if case["mode"] == "RECOVER":
                if (observation["reopened_admission_sha256"] != case["admission_sha256"]
                        or not observation["destination_present"]):
                    flags.append("REOPENED_ADMISSION_NOT_DEMONSTRATED")
            elif (observation["destination_present"]
                  or observation["reopened_admission_sha256"] is not None):
                flags.append("NEGATIVE_CONTROL_PUBLICATION")
        rows.append({"case_sha256": identity, "mode": case["mode"], "flags": flags,
                     "observation_sha256": None if observation is None
                     else observation["report_sha256"],
                     "elapsed_ns": None if observation is None else observation["elapsed_ns"]})
    passed = sum(not row["flags"] for row in rows)
    result = {"schema": "scorpion.recovery-campaign-evaluation.v1",
              "authority": "RESEARCH_ONLY", "plan_sha256": expected_plan, "as_of_ns": as_of_ns,
              "registered": len(cases), "observed": len(seen), "passed": passed, "cases": rows,
              "status": "COMPLETE_DECLARED_RECOVERY_EVIDENCE" if passed == len(cases)
              else "RECOVERY_EVIDENCE_INCOMPLETE_OR_FAILED",
              "remote_host_attestation_verified": False, "trusted_clock_verified": False,
              "hidden_attempts_excluded": False, "certifies_recovery_sla": False,
              "authorizes_orders": False, "authorizes_model_promotion": False,
              "authorizes_deletion": False, "authorizes_redistribution": False}
    return {**result, "report_sha256": stable_hash(result)}
