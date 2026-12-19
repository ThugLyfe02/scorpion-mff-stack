"""Evidence-bound failure signatures and a reproducible staged regression registry."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .ledger import Event, IntegrityError, Lake, digest, utc
from .operations import chaos_drills

# Only actual implemented drills can be marked executable. New unknown failures
# are preserved for human-reviewed test development, never claimed as repaired.
DRILL_INVARIANTS = {
    "duplicate_replay": "EXACTLY_ONCE_DATASET_MEMBERSHIP",
    "conflict_atomic_rollback": "ATOMIC_EVIDENCE_BATCH",
    "backup_restore": "INDEPENDENT_RESTORE_ANCHOR",
    "immutable_delete": "APPEND_ONLY_EVIDENCE",
    "synthetic_truth_exclusion": "PROVENANCE_SEPARATION",
}


@dataclass(frozen=True, slots=True)
class Antibody:
    incident_event: str
    signature: str
    invariant: str
    drill: str | None
    state: str


def learn_incident(
    lake: Lake,
    incident_id: str,
    *,
    component: str,
    failure_class: str,
    desired_invariant: str,
    drill: str | None = None,
    now: datetime | None = None,
) -> str:
    incident = lake.get(incident_id)
    if incident.body["kind"] != "INCIDENT" or not all(
        x.strip() for x in (component, failure_class, desired_invariant)
    ):
        raise ValueError("incident evidence and failure mechanism required")
    if drill is not None and DRILL_INVARIANTS.get(drill) != desired_invariant:
        raise IntegrityError("drill does not establish claimed invariant")
    signature = digest([component, failure_class, desired_invariant])
    antibody = Antibody(
        incident_id,
        signature,
        desired_invariant,
        drill,
        "STAGING_REGRESSION_REGISTERED" if drill else "NEEDS_REGRESSION",
    )
    payload = asdict(antibody)
    source_id = digest([signature, incident_id])
    prior = [r for r in lake.records(kind="RESEARCH") if r.body["source_id"] == source_id]
    if prior:
        if prior[0].body["payload"] != payload:
            raise IntegrityError("incident learning record immutable")
        return prior[0].event_id
    stamp = utc(now or datetime.now(UTC))
    return lake.append(
        [
            Event(
                "RESEARCH",
                "immune",
                source_id,
                signature,
                stamp,
                stamp,
                incident.body["provenance"],
                payload,
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


def run_immune_regressions(
    lake: Lake,
    *,
    campaign_id: str,
    now: datetime | None = None,
) -> dict[str, object]:
    if not campaign_id.strip():
        raise ValueError("campaign identity required")
    lake.verify()
    registered = [r for r in lake.records(kind="RESEARCH") if r.body["source"] == "immune"]
    outcomes = chaos_drills()
    payload = {
        "campaign": campaign_id,
        "drills": outcomes,
        "antibodies": [
            {
                "id": r.event_id,
                "signature": r.body["subject"],
                "state": (
                    "STAGING_PASS" if outcomes.get(r.body["payload"]["drill"]) else "NEEDS_REVIEW"
                ),
            }
            for r in registered
        ],
        "passed": all(outcomes.values()),
        "scope": "ISOLATED_DB_ONLY",
    }
    prior = [r for r in lake.records(kind="CHAOS") if r.body["source_id"] == campaign_id]
    if prior:
        if prior[0].body["payload"] != payload:
            raise IntegrityError("regression campaign already sealed with different results")
        return dict(payload)
    stamp = utc(now or datetime.now(UTC))
    lake.append(
        [Event("CHAOS", "immune", campaign_id, campaign_id, stamp, stamp, "SYNTHETIC", payload)],
        now=datetime.fromisoformat(stamp),
    )
    return dict(payload)
