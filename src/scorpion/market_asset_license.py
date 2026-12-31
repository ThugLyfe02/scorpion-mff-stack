"""Offline signed entitlement for fixed aggregate research analytics.

No hosted endpoints, authentication session, usage billing or redistribution
right is implied. A separate reviewed authenticated API may call this boundary.
The signer is deliberately external; only a pinned public key is accepted.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex, _unique_json
from .institutional_evidence_vault import _read, _stamp
from .market_intelligence_assets import MIN_GROUP, digest, integer, opaque, verify_report
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json

DOMAIN = b"scorpion.market-analytics-license.v1\x00"
PRODUCTS = frozenset({"COUNTERFACTUAL_COVERAGE", "CAPACITY_COVERAGE", "TRANSFER_COVERAGE",
                      "RESEARCH_TRIAL_COVERAGE"})


def signing_bytes(payload: dict[str, Any]) -> bytes:
    _fields(payload, {"schema", "authority", "audience", "report_sha256", "products",
                      "issued_at", "expires_at"})
    if (payload["schema"], payload["authority"]) != (
        "scorpion.market-analytics-license.v1", "AGGREGATE_REVIEW_ONLY",
    ):
        raise ValueError("license domain")
    opaque(payload["audience"])
    digest(payload["report_sha256"])
    items = payload["products"]
    if (not isinstance(items, list) or not items or not all(isinstance(x, str) for x in items)
            or items != sorted(set(items)) or not set(items) <= PRODUCTS):
        raise ValueError("license product roster")
    lifetime = _stamp(payload["expires_at"])-_stamp(payload["issued_at"])
    if not timedelta(0) < lifetime <= timedelta(days=7):
        raise ValueError("license lifetime")
    return DOMAIN+canonical_json(payload).encode()


def _coverage(total: object, known: object) -> dict[str, int] | None:
    n = integer(total, 0, 2000)
    k = integer(known, 0, n)
    return {"total": n, "known": k, "unknown": n-k} if n >= MIN_GROUP else None


def project(report: dict[str, Any], product: str) -> object:
    """Fixed coverage-only products, no raw signals, timestamps, IDs, marks or returns.

    Small groups are suppressed. This is not differential privacy and cannot
    prevent all inference across many separately licensed releases.
    """
    if product == "COUNTERFACTUAL_COVERAGE":
        return [{"delay_ms": integer(row["delay_ms"], 0, 5000),
                 "baseline": _coverage(row["baseline_total"], row["baseline_known"]),
                 "comparison": _coverage(row["comparison_total"], row["comparison_known"])}
                for row in report["counterfactual"]]
    if product == "CAPACITY_COVERAGE":
        return [{"clip": integer(row["clip"], 1, 4),
                 "coverage": _coverage(row["total"], row["known"])}
                for row in report["capacity"]]
    if product == "TRANSFER_COVERAGE":
        # No market pair identities; only merged declared comparison coverage.
        rows = report["transfer"]
        total = sum(integer(row["baseline_total"], 0, 2000) for row in rows)
        first = sum(integer(row["baseline_known"], 0, row["baseline_total"]) for row in rows)
        second = sum(integer(row["comparison_known"], 0, row["comparison_total"]) for row in rows)
        if total != sum(integer(row["comparison_total"], 0, 2000) for row in rows):
            raise ValueError("transfer coverage mismatch")
        return {"baseline": _coverage(total, first), "comparison": _coverage(total, second)}
    if product == "RESEARCH_TRIAL_COVERAGE":
        total = sum(integer(row["pairs"], 1, 2000) for row in report["research_economics"])
        return {"matched_declared_trials": total if total >= MIN_GROUP else None}
    raise ValueError("unknown product")


def redeem(report: dict[str, Any], envelope: dict[str, Any], *, public_key: bytes,
           audience: str, product: str, as_of: datetime) -> dict[str, object]:
    verify_report(report)
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("license payload required")
    message = signing_bytes(payload)
    if (as_of.utcoffset() is None or opaque(audience) != payload["audience"]
            or payload["report_sha256"] != report["report_sha256"]
            or product not in payload["products"]
            or not _stamp(payload["issued_at"]) <= as_of < _stamp(payload["expires_at"])):
        raise ValueError("license audience, report, product or time denied")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(_hex(envelope["signature"], 64),
                                                              message)
    except InvalidSignature:
        raise ValueError("license signature denied") from None
    classification = report.get("data_class")
    if classification not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("data classification")
    return {"schema": "scorpion.market-analytics-product.v1", "authority": "AGGREGATE_REVIEW_ONLY",
            "product": product, "data_class": classification, "coverage": project(report, product),
            "source_authenticity_verified": False, "certifies_performance": False,
            "authorizes_orders": False, "authorizes_data_redistribution": False}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--license", type=Path, required=True)
    p.add_argument("--public-key", required=True)
    p.add_argument("--audience", required=True)
    p.add_argument("--product", choices=sorted(PRODUCTS), required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    try:
        report = _unique_json(_read(args.report, 16 << 20, private=True))
        permit = _unique_json(_read(args.license, 32768, private=True))
        output = redeem(report, permit, public_key=_hex(args.public_key, 32),
                        audience=args.audience, product=args.product, as_of=datetime.now(UTC))
        publish_private_artifact(args.out, canonical_json(output).encode())
        print('{"status":"AGGREGATE_WRITTEN","authorizes_orders":false}')
        return 0
    except Exception:
        print('{"status":"ANALYTICS_LICENSE_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
