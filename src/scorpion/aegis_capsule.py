"""Prospective failure forecasts with separate registrar, agent and resolver keys.

A signed clock declaration is not a trusted timestamp. External pre-outcome
retention is required. This module is a scoreboard, not a capability issuer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .aegis_arena import _number, _pin
from .aegis_court import CourtCase, CourtReport, Forecast, Outcome, evaluate_court
from .aegis_science import _aware, _digest
from .execution_meta_labels import _fields, _hex, _stamp, _text
from .provenance import canonical_json, stable_hash

DOMAIN = b"scorpion.time-capsule.v1\x00"


@dataclass(frozen=True, slots=True)
class CapsuleReview:
    plan_sha256: str
    evidence_sha256: str
    court: CourtReport
    sequential_inference_eligible: bool
    blockers: tuple[str, ...]
    report_sha256: str
    signatures_verified: bool = True
    independent_timestamp_verified: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def _verify(key: bytes, role: str, payload: object, signature: object) -> None:
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(
            _hex(signature, 64), DOMAIN+role.encode()+b"\x00"+canonical_json(payload).encode(),
        )
    except InvalidSignature as exc:
        raise ValueError("capsule signature mismatch") from exc


def review_capsules(
    plan: Path, plan_pin: str, evidence: Path, evidence_pin: str,
    trust: Path, trust_pin: str, *, as_of: datetime,
) -> CapsuleReview:
    if not _aware(as_of):
        raise ValueError("capsule clock")
    cfg = _pin(trust, trust_pin, 32768)
    _fields(cfg, {"schema", "registrar", "resolver", "agents"})
    if cfg["schema"] != "scorpion.capsule-trust.v1":
        raise ValueError("capsule trust schema")
    registrar, resolver = _hex(cfg["registrar"], 32), _hex(cfg["resolver"], 32)
    if not isinstance(cfg["agents"], dict) or not 2 <= len(cfg["agents"]) <= 32:
        raise ValueError("capsule agent roster")
    keys = {name: _hex(key, 32) for name, key in cfg["agents"].items()}
    if len(set([registrar, resolver, *keys.values()])) != len(keys)+2:
        raise ValueError("capsule key separation")
    env = _pin(plan, plan_pin, 1 << 20)
    _fields(env, {"payload", "signature"})
    payload = env["payload"]
    _fields(payload, {"schema", "authority", "trust_sha256", "registered", "reference",
                      "alpha", "cases"})
    if (
        payload["schema"] != "scorpion.capsule-plan.v1"
        or payload["authority"] != "RESEARCH_ONLY" or payload["trust_sha256"] != trust_pin
    ):
        raise ValueError("capsule plan scope")
    _verify(registrar, "register", payload, env["signature"])
    registered = _stamp(payload["registered"])
    if registered > as_of or not isinstance(payload["cases"], list):
        raise ValueError("capsule registration")
    if not 1 <= len(payload["cases"]) <= 1024:
        raise ValueError("capsule case count")
    cases = []
    for row in payload["cases"]:
        _fields(row, {"identity", "cutoff", "resolves", "failure_definition_sha256"})
        definition = _text(row["failure_definition_sha256"])
        _digest(definition)
        case = CourtCase(_text(row["identity"]), _stamp(row["cutoff"]), _stamp(row["resolves"]))
        if registered >= case.cutoff:
            raise ValueError("capsule late registration")
        cases.append(case)
    by_case = {c.identity: c for c in cases}
    if len(by_case) != len(cases):
        raise ValueError("capsule duplicate case")
    data = _pin(evidence, evidence_pin, 16 << 20)
    _fields(data, {"schema", "plan_sha256", "forecasts", "outcomes"})
    if data["schema"] != "scorpion.capsule-evidence.v1" or data["plan_sha256"] != plan_pin:
        raise ValueError("capsule evidence scope")
    forecasts: list[Forecast] = []
    outcomes: list[Outcome] = []
    for name, limit in (("forecasts", len(cases)*len(keys)), ("outcomes", len(cases))):
        if not isinstance(data[name], list) or len(data[name]) > limit:
            raise ValueError("capsule evidence count")
        for envelope in data[name]:
            _fields(envelope, {"payload", "signature"})
            row = envelope["payload"]
            if name == "forecasts":
                _fields(row, {"plan_sha256", "agent", "case", "probability", "issued",
                              "obituary_sha256"})
                agent = _text(row["agent"])
                if agent not in keys:
                    raise ValueError("capsule unknown agent")
                _digest(_text(row["obituary_sha256"]))
                _verify(keys[agent], "forecast", row, envelope["signature"])
                issued = _stamp(row["issued"])
                if issued < registered:
                    raise ValueError("capsule forecast predates registration")
                forecasts.append(Forecast(agent, _text(row["case"]),
                                          _number(row["probability"], 0, 1), issued))
            else:
                _fields(row, {"plan_sha256", "case", "value", "available", "source_sha256"})
                _digest(_text(row["source_sha256"]))
                _verify(resolver, "resolve", row, envelope["signature"])
                if type(row["value"]) is not int:
                    raise ValueError("capsule outcome type")
                outcomes.append(Outcome(_text(row["case"]), row["value"], _stamp(row["available"])))
            if row["plan_sha256"] != plan_pin:
                raise ValueError("capsule cross-plan evidence")
    report = evaluate_court(
        tuple(cases), tuple(keys), tuple(forecasts), tuple(outcomes),
        reference=_text(payload["reference"]), alpha=_number(payload["alpha"], 0.000001, 0.05),
        as_of=as_of,
    )
    elapsed = sorted((c for c in cases if c.resolves <= as_of), key=lambda c: c.cutoff)
    availability = {o.case: o.available for o in outcomes}
    sequential = all(
        a.identity in availability and availability[a.identity] <= b.cutoff
        for a, b in zip(elapsed[:-1], elapsed[1:], strict=True)
    )
    blockers = ["EXTERNAL_PRE_OUTCOME_RETENTION_REQUIRED", "SOURCE_RESOLUTION_NOT_RECONSTRUCTED"]
    if not sequential:
        blockers.append("OVERLAPPING_OR_UNRESOLVED_CASES_NO_SEQUENTIAL_INFERENCE")
    if any(s.status == "INCOMPLETE" for s in report.scores):
        blockers.append("INCOMPLETE_SCOREBOARD")
    material = (plan_pin, evidence_pin, report, sequential, tuple(blockers))
    return CapsuleReview(*material, stable_hash(("capsule-review-v1", material)))
