from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .compounding_assets import register_failure_antibody


@dataclass(frozen=True, slots=True)
class Incident:
    component: str
    failure_class: str
    invariant: str
    evidence_hash: str
    regression_test: str


@dataclass(frozen=True, slots=True)
class ChaosCase:
    case_id: str
    component: str
    injection: str
    expected_invariant: str


_INJECTIONS = {
    "DUPLICATE_EVENT": "duplicate_delivery",
    "STALE_QUOTE": "delay_market_data",
    "CRASH_DURING_WRITE": "kill_during_commit",
    "UNKNOWN_ACK": "drop_ack_after_submission",
    "CLOCK_REGRESSION": "rewind_source_clock",
    "QUEUE_SATURATION": "saturate_ingress_queue",
}


def learn_incident(path: str, incident: Incident) -> ChaosCase:
    injection = _INJECTIONS.get(incident.failure_class, "replay_failure_signature")
    signature = f"{incident.component}:{incident.failure_class}"
    register_failure_antibody(
        path,
        failure_signature=signature,
        invariant_name=incident.invariant,
        regression_test=incident.regression_test,
        evidence_hash=incident.evidence_hash,
    )
    cid = hashlib.sha256(
        json.dumps(
            {"signature": signature, "injection": injection, "invariant": incident.invariant},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return ChaosCase(cid, incident.component, injection, incident.invariant)
