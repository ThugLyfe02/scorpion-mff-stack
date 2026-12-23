"""Read-only operational diagnosis and narrowly scoped synthetic lab proposals."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class IncidentKind(StrEnum):
    MISSING_HEARTBEAT = "MISSING_HEARTBEAT"
    MALFORMED_HEARTBEAT = "MALFORMED_HEARTBEAT"
    STALE_HEARTBEAT = "STALE_HEARTBEAT"
    CLOCK_ANOMALY = "CLOCK_ANOMALY"
    HALTED = "HALTED"
    RECOVERING = "RECOVERING"
    NOT_CAPTURING = "NOT_CAPTURING"
    COUNTER_REGRESSION = "COUNTER_REGRESSION"
    CAPTURE_OBSERVED = "CAPTURE_OBSERVED"


@dataclass(frozen=True, slots=True)
class Diagnosis:
    kind: IncidentKind
    next_action: str
    authority: str = "OBSERVATION_ONLY"

    @property
    def incident_id(self) -> str:
        payload = json.dumps([self.kind, self.next_action, self.authority])
        return hashlib.sha256(payload.encode()).hexdigest()


def diagnose(
    health: bytes | None, now: datetime, previous: bytes | None = None,
    *, max_age: timedelta = timedelta(seconds=15),
) -> Diagnosis:
    if now.utcoffset() is None or max_age <= timedelta(0):
        raise ValueError("aware clock and positive freshness required")
    if health is None:
        return Diagnosis(IncidentKind.MISSING_HEARTBEAT, "REVIEW_HOST_AND_SERVICE")
    if len(health) > 4096:
        return Diagnosis(IncidentKind.MALFORMED_HEARTBEAT, "PRESERVE_AND_REVIEW_STATE")

    def parse(payload: bytes) -> tuple[str, datetime, tuple[int, int, int]]:
        if len(payload) > 4096:
            raise ValueError("oversized health payload")
        data = json.loads(payload)
        if data["authority"] != "CAPTURE_ONLY" or data["coverage"] != "UNPROVEN":
            raise ValueError("unexpected authority")
        phase = data["phase"]
        observed = datetime.fromisoformat(data["observed"])
        a, d, r = data["accepted"], data["duplicates"], data["rejected"]
        if (
            phase not in {"STARTING", "CAPTURING", "RECOVERING", "HALTED", "STOPPED"}
            or observed.utcoffset() is None
            or any(type(n) is not int or n < 0 for n in (a, d, r))
        ):
            raise ValueError("invalid health")
        return str(phase), observed, (int(a), int(d), int(r))

    try:
        phase, observed, counters = parse(health)
        old = parse(previous) if previous is not None else None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return Diagnosis(IncidentKind.MALFORMED_HEARTBEAT, "PRESERVE_AND_REVIEW_STATE")
    if observed > now or (old is not None and observed < old[1]):
        return Diagnosis(IncidentKind.CLOCK_ANOMALY, "REVIEW_CLOCK_AND_EVIDENCE")
    if phase == "HALTED":
        return Diagnosis(IncidentKind.HALTED, "INDEPENDENT_OPERATOR_REVIEW")
    if now - observed > max_age:
        return Diagnosis(IncidentKind.STALE_HEARTBEAT, "REVIEW_HOST_AND_SERVICE")
    if old is not None and any(a < b for a, b in zip(counters, old[2], strict=True)):
        return Diagnosis(IncidentKind.COUNTER_REGRESSION, "REVIEW_SESSION_BOUNDARY")
    if phase == "RECOVERING":
        return Diagnosis(IncidentKind.RECOVERING, "OBSERVE_BOUNDED_RECOVERY")
    if phase != "CAPTURING":
        return Diagnosis(IncidentKind.NOT_CAPTURING, "CHECK_READINESS")
    return Diagnosis(IncidentKind.CAPTURE_OBSERVED, "VERIFY_COVERAGE_INDEPENDENTLY")


class LabTask(StrEnum):
    SYNTHETIC_CAPTURE = "SYNTHETIC_CAPTURE"
    SYNTHETIC_FAULT_REPLAY = "SYNTHETIC_FAULT_REPLAY"
    HEARTBEAT_INSPECTION = "HEARTBEAT_INSPECTION"
    SYNTHETIC_LATENCY = "SYNTHETIC_LATENCY"


@dataclass(frozen=True, slots=True)
class LabTarget:
    identity: str
    owned_synthetic: bool
    network_disabled: bool
    production_credentials_absent: bool
    broker_access_absent: bool


@dataclass(frozen=True, slots=True)
class LabProposal:
    target: str
    task: LabTask
    evidence_digest: str
    disposition: str = "REVIEW_ONLY"


def stage_lab(
    target: LabTarget, task: LabTask, evidence_digest: str,
    approved_targets: frozenset[str],
) -> LabProposal:
    """Declarative only. Never launch an agent, shell, browser or external task."""
    if (
        not target.identity or target.identity not in approved_targets
        or not all((
            target.owned_synthetic, target.network_disabled,
            target.production_credentials_absent, target.broker_access_absent,
        ))
        or not isinstance(task, LabTask)
        or len(evidence_digest) != 64
        or any(c not in "0123456789abcdef" for c in evidence_digest)
    ):
        raise ValueError("unqualified lab proposal")
    return LabProposal(target.identity, task, evidence_digest)
