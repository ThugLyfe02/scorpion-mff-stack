"""Signed benchmark custody and bounded resource review.

Signatures attest retained bytes, not measurement truth or physical independence.
No report grants execution, component removal or deployment authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .aegis_arena import _pin
from .aegis_marginal import MarginalReport, review_marginal
from .aegis_science import _aware, _digest
from .execution_meta_labels import _fields, _hex, _stamp, _text
from .provenance import canonical_json, stable_hash

DOMAIN = b"scorpion.singularity-measurement.v1\x00"


@dataclass(frozen=True, slots=True)
class MeasurementReceipt:
    benchmark_sha256: str
    reconstructed_sha256: str
    trust_sha256: str
    receipt_sha256: str
    sequence: int
    previous_sha256: str
    witnessed_at: datetime
    signature_verified: bool = True
    physical_independence_verified: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def verify_measurement(
    benchmark: Path, benchmark_pin: str, trust: Path, trust_pin: str,
    receipt: Path, receipt_pin: str, *, sequence: int, previous: str,
    verify_at: datetime,
) -> MeasurementReceipt:
    _digest(previous)
    if (
        type(sequence) is not int or not 1 <= sequence <= 1000000
        or (sequence == 1) != (previous == "0"*64) or not _aware(verify_at)
    ):
        raise ValueError("measurement receipt chain scope")
    cfg = _pin(trust, trust_pin, 8192)
    _fields(cfg, {"schema", "authority", "witness", "public_key", "valid_from", "valid_until"})
    if cfg["schema"] != "scorpion.measurement-trust.v1" or cfg["authority"] != "RESEARCH_ONLY":
        raise ValueError("measurement trust scope")
    env = _pin(receipt, receipt_pin, 16384)
    _fields(env, {"payload", "signature"})
    payload = env["payload"]
    if not isinstance(payload, dict):
        raise ValueError("measurement payload")
    _fields(payload, {"schema", "authority", "trust_sha256", "witness", "sequence",
                      "previous_sha256", "benchmark_sha256", "reconstructed_sha256",
                      "witnessed_at"})
    stamp = _stamp(payload["witnessed_at"])
    if (
        payload["schema"] != "scorpion.measurement-receipt.v1"
        or payload["authority"] != "RESEARCH_ONLY" or payload["trust_sha256"] != trust_pin
        or payload["witness"] != _text(cfg["witness"])
        or type(payload["sequence"]) is not int or payload["sequence"] != sequence
        or payload["previous_sha256"] != previous or payload["benchmark_sha256"] != benchmark_pin
        or not _stamp(cfg["valid_from"]) <= stamp <= min(verify_at, _stamp(cfg["valid_until"]))
    ):
        raise ValueError("measurement receipt scope mismatch")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(cfg["public_key"], 32)).verify(
            _hex(env["signature"], 64), DOMAIN+canonical_json(payload).encode(),
        )
    except InvalidSignature as exc:
        raise ValueError("measurement signature mismatch") from exc
    rebuilt = review_marginal(benchmark, benchmark_pin)
    if payload["reconstructed_sha256"] != rebuilt.report_sha256:
        raise ValueError("measurement reconstruction mismatch")
    return MeasurementReceipt(benchmark_pin, rebuilt.report_sha256, trust_pin, receipt_pin,
                              sequence, previous, stamp)


@dataclass(frozen=True, slots=True)
class BudgetReview:
    stratum: str
    mode: str
    state: str
    reasons: tuple[str, ...]
    cpu_saving_fraction: float
    extra_peak_python_bytes: int


@dataclass(frozen=True, slots=True)
class ComplexityReview:
    marginal_sha256: str
    maximum_extra_peak_bytes: int
    minimum_cpu_saving: float
    rows: tuple[BudgetReview, ...]
    report_sha256: str
    authority: str = "RESEARCH_PLANNING_ONLY"
    authorizes_removal: bool = False
    authorizes_orders: bool = False


def assess_complexity(
    marginal: MarginalReport, *, maximum_extra_peak_bytes: int, minimum_cpu_saving: float,
) -> ComplexityReview:
    if (
        type(maximum_extra_peak_bytes) is not int
        or not 0 <= maximum_extra_peak_bytes <= 2**40
        or not 0 < minimum_cpu_saving <= 1
    ):
        raise ValueError("complexity review budget")
    rows = []
    for item in marginal.resources:
        if item.mode == "REFERENCE":
            continue
        reasons = []
        if not item.exact_decision_agreement:
            reasons.append("BEHAVIOR_REGRESSION")
        if item.dominated:
            reasons.append("RESOURCE_DOMINATED")
        if item.cpu_saving_fraction < minimum_cpu_saving:
            reasons.append("CPU_SAVINGS_BELOW_THRESHOLD")
        if item.p99_saved_ns < 0:
            reasons.append("TAIL_LATENCY_REGRESSION")
        if item.extra_peak_python_bytes > maximum_extra_peak_bytes:
            reasons.append("ALLOCATION_BUDGET_EXCEEDED")
        rows.append(BudgetReview(
            item.stratum, item.mode, "INVESTIGATE" if reasons else "REVIEW_REQUIRED",
            tuple(reasons), item.cpu_saving_fraction, item.extra_peak_python_bytes,
        ))
    material = (marginal.report_sha256, maximum_extra_peak_bytes, minimum_cpu_saving, tuple(rows))
    return ComplexityReview(*material, stable_hash(("complexity-review-v1", material)))
