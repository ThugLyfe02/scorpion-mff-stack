"""Versioned, aggregate-only forward evidence contract; identical on both peers.

The receiver validates structure, lineage and arithmetic, not the underlying
market observations. Authentication proves possession of a shared secret only.
"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime
from typing import Any

from .wire import canonical, position

ZERO = "0" * 64
SCHEMA = "scorpion.stock.forward-knowledge.v1"
CERT = "scorpion.stock.replay-certificate.v1"
AUTHORITY = {"research_only": True, "execution_authority": False, "promotion_authority": False}
SCOPE_COUNTS = (
    "snapshots",
    "candidate_symbols",
    "forecast_count",
    "closed",
    "scored",
    "unknown_closed",
    "pending",
)
CERT_HASHES = (
    "certificate_recipe_hash",
    "prediction_recipe_hash",
    "decision_quality_implementation_hash",
    "prediction_report_hash",
    "decision_quality_hash",
)
CERT_FIELDS = {
    "schema",
    *CERT_HASHES,
    "journal_name",
    "journal_anchor",
    "evaluation_cutoff",
    "snapshot_count",
    "forecast_count",
    "label_count",
    "scopes",
    "timestamp_scope",
    "actual_fill_claim",
    "return_claim",
    *AUTHORITY,
    "replay_certificate_hash",
}
GENESIS_ACK: dict[str, Any] = {"sequence": 0, "head": ZERO, "certificate_hash": ZERO}


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def count(value: Any) -> int:
    return position({"sequence": value, "head": ZERO})[0]


def hash_value(value: Any) -> str:
    return position({"sequence": 0, "head": value})[1]


def stamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise TypeError("invalid certificate cutoff")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("certificate cutoff must be timezone-aware")
    return result


def check_authority(document: dict[str, Any]) -> None:
    if any(document.get(key) is not value for key, value in AUTHORITY.items()):
        raise ValueError("forward knowledge cannot carry promotion or execution authority")


def ack(value: dict[str, Any]) -> dict[str, Any]:
    if set(value) != set(GENESIS_ACK):
        raise ValueError("invalid forward ACK fields")
    seq, head = position({"sequence": value["sequence"], "head": value["head"]})
    certificate = hash_value(value["certificate_hash"])
    if (seq == 0 and (head != ZERO or certificate != ZERO)) or (
        seq > 0 and (head == ZERO or certificate == ZERO)
    ):
        raise ValueError("invalid forward ACK genesis")
    return dict(value)


def certificate(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != CERT_FIELDS or value["schema"] != CERT:
        raise ValueError("invalid forward certificate schema")
    check_authority(value)
    if (
        value["timestamp_scope"] != "LOCAL_CHAIN_NOT_EXTERNAL_TIMESTAMP"
        or value["actual_fill_claim"] is not False
        or value["return_claim"] is not False
    ):
        raise ValueError("certificate exceeds evidence boundary")
    for key in CERT_HASHES:
        hash_value(value[key])
    if not re.fullmatch(r"forward-predictions-[0-9a-f]{16}\.sqlite", str(value["journal_name"])):
        raise ValueError("invalid journal identity")
    if value["journal_name"] != f"forward-predictions-{value['prediction_recipe_hash'][:16]}.sqlite":
        raise ValueError("journal recipe mismatch")
    anchor = value["journal_anchor"]
    if not isinstance(anchor, list) or len(anchor) != 2:
        raise ValueError("invalid journal anchor")
    seq, head = position({"sequence": anchor[0], "head": anchor[1]})
    stamp(value["evaluation_cutoff"])
    snapshots, forecasts, labels = (
        count(value[k]) for k in ("snapshot_count", "forecast_count", "label_count")
    )
    if seq != snapshots + labels or labels > forecasts or (seq == 0) != (head == ZERO):
        raise ValueError("certificate chain count mismatch")
    scopes = value["scopes"]
    if not isinstance(scopes, list) or len(scopes) > 10000:
        raise ValueError("invalid scope inventory")
    ids = []
    for scope in scopes:
        if not isinstance(scope, dict) or set(scope) != {"scope_hash", *SCOPE_COUNTS}:
            raise ValueError("invalid scope schema")
        ids.append(hash_value(scope["scope_hash"]))
        s, c, f, closed, scored, unknown, pending = (count(scope[k]) for k in SCOPE_COUNTS)
        if s == 0 or f > c or closed != scored + unknown or f != closed + pending:
            raise ValueError("scope accounting mismatch")
    if ids != sorted(set(ids)):
        raise ValueError("scope order or uniqueness mismatch")
    if (
        sum(s["snapshots"] for s in scopes) != snapshots
        or sum(s["forecast_count"] for s in scopes) != forecasts
        or sum(s["scored"] for s in scopes) > labels
    ):
        raise ValueError("aggregate scope accounting mismatch")
    if hash_value(value["replay_certificate_hash"]) != digest(
        {k: v for k, v in value.items() if k != "replay_certificate_hash"}
    ):
        raise ValueError("certificate digest mismatch")
    return value


def endpoint(value: dict[str, Any]) -> dict[str, Any]:
    return ack(
        {
            "sequence": value["journal_anchor"][0],
            "head": value["journal_anchor"][1],
            "certificate_hash": value["replay_certificate_hash"]
            if value["journal_anchor"][0]
            else ZERO,
        }
    )


def progression(prior: dict[str, Any], current: dict[str, Any]) -> None:
    """No pooling or rewriting existing cohorts. Expired unknowns can later score."""
    if (
        prior["journal_name"] != current["journal_name"]
        or prior["prediction_recipe_hash"] != current["prediction_recipe_hash"]
        or stamp(prior["evaluation_cutoff"]) > stamp(current["evaluation_cutoff"])
        or endpoint(prior)["sequence"] >= endpoint(current)["sequence"]
    ):
        raise ValueError("journal, cutoff or anchor regressed; use a new stream for a new recipe")
    for key in ("snapshot_count", "forecast_count", "label_count"):
        if prior[key] > current[key]:
            raise ValueError("journal aggregate regressed")
    new_scopes = {s["scope_hash"]: s for s in current["scopes"]}
    for old in prior["scopes"]:
        new = new_scopes.get(old["scope_hash"])
        if new is None or any(
            old[k] > new[k]
            for k in ("snapshots", "candidate_symbols", "forecast_count", "closed", "scored")
        ):
            raise ValueError("historical scope missing or regressed")


# Supplier-authenticated aggregate score projection. The receiver cannot
# independently recompute the underlying market outcomes from these aggregates.
QUALITY_COUNTS = ("calibrated_scored", "issued_scored")
QUALITY_FIELDS = (
    "brier",
    "prior_brier",
    "calibrated_brier",
    "calibrated_prior_brier",
    "issued_direction_accuracy",
    "prior_improvement_lower",
    "prior_improvement_upper",
    "neutral_improvement_lower",
    "neutral_improvement_upper",
)


def quality_projection(report: dict[str, Any], cert: dict[str, Any]) -> list[dict[str, Any]]:
    if (
        report.get("report_hash") != cert["prediction_report_hash"]
        or digest({k: v for k, v in report.items() if k != "report_hash"})
        != cert["prediction_report_hash"]
        or report["journal_anchor"] != cert["journal_anchor"]
        or report["evaluation_cutoff"] != cert["evaluation_cutoff"]
    ):
        raise ValueError("projection report does not bind replay certificate")
    check_authority(report)
    if [{k: s[k] for k in ("scope_hash", *SCOPE_COUNTS)} for s in report["scopes"]] != cert["scopes"]:
        raise ValueError("projection report scope mismatch")
    return validate_quality(
        [
            {k: s[k] for k in ("scope_hash", *QUALITY_COUNTS, *QUALITY_FIELDS)}
            for s in report["scopes"]
        ],
        cert,
    )


def validate_quality(projection: Any, cert: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(projection, list) or len(projection) != len(cert["scopes"]):
        raise ValueError("quality projection scope count mismatch")
    for item, scope in zip(projection, cert["scopes"], strict=True):
        if (
            not isinstance(item, dict)
            or set(item) != {"scope_hash", *QUALITY_COUNTS, *QUALITY_FIELDS}
            or item["scope_hash"] != scope["scope_hash"]
        ):
            raise ValueError("quality projection scope identity mismatch")
        calibrated, issued = (count(item[k]) for k in QUALITY_COUNTS)
        if max(calibrated, issued) > scope["scored"]:
            raise ValueError("quality projection subset exceeds scored cases")
        for key in QUALITY_FIELDS:
            n = (
                calibrated
                if key.startswith("calibrated_")
                else issued
                if key == "issued_direction_accuracy"
                else scope["closed"]
                if "_improvement_" in key
                else scope["scored"]
            )
            val = item[key]
            if n == 0:
                if val is not None:
                    raise ValueError("unsupported quality metric")
                continue
            lower = -1 if "_improvement_" in key else 0
            upper = 0.25 if key.startswith("neutral_improvement_") else 1
            if type(val) not in (int, float) or not math.isfinite(val) or not lower <= val <= upper:
                raise ValueError("quality metric outside expected range")
        for prefix in ("prior", "neutral"):
            lo, hi = item[f"{prefix}_improvement_lower"], item[f"{prefix}_improvement_upper"]
            if lo is not None and hi is not None and lo > hi:
                raise ValueError("inverted missingness bounds")
        if scope["closed"]:
            unknown = scope["unknown_closed"]
            known = scope["scored"]
            for prefix, known_delta, minimum, maximum in (
                ("prior", (item["prior_brier"] - item["brier"]) if known else 0, -1, 1),
                ("neutral", (0.25 - item["brier"]) if known else 0, -0.75, 0.25),
            ):
                lo, hi = item[f"{prefix}_improvement_lower"], item[f"{prefix}_improvement_upper"]
                floor = (known * known_delta + unknown * minimum) / scope["closed"]
                ceiling = (known * known_delta + unknown * maximum) / scope["closed"]
                if lo < floor - 1e-12 or hi > ceiling + 1e-12:
                    raise ValueError("quality bounds contradict known Brier scores")
    return projection


def make_batch(
    previous: dict[str, Any], current: dict[str, Any], quality: list[dict[str, Any]]
) -> dict[str, Any]:
    body = {
        "schema": SCHEMA,
        "previous": ack(previous),
        "certificate": certificate(current),
        "quality": validate_quality(quality, current),
        **AUTHORITY,
    }
    result = {**body, "batch_hash": digest(body)}
    return batch(result)


def batch(value: dict[str, Any]) -> dict[str, Any]:
    if set(value) != {"schema", "previous", "certificate", "quality", *AUTHORITY, "batch_hash"}:
        raise ValueError("invalid forward delta fields")
    if value["schema"] != SCHEMA:
        raise ValueError("invalid forward delta schema")
    check_authority(value)
    previous, current = ack(value["previous"]), certificate(value["certificate"])
    validate_quality(value["quality"], current)
    if endpoint(current)["sequence"] <= previous["sequence"]:
        raise ValueError("forward delta must advance retained evidence")
    if hash_value(value["batch_hash"]) != digest(
        {k: v for k, v in value.items() if k != "batch_hash"}
    ):
        raise ValueError("forward delta digest mismatch")
    return value
