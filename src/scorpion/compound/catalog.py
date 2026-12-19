"""Dataset admission and product-oriented evidence export.

These are research boundaries, not commercial licensing agreements. All
downstream claims must reference immutable members in a verified lake.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .ledger import DatasetIdentity, Event, IntegrityError, Lake, digest, require_digest, utc

_PRODUCT_KINDS = {
    "research": frozenset({"GENOME", "FALSIFICATION", "REPLICATION", "RESEARCH", "DATASET"}),
    "execution": frozenset({"COUNTERFACTUAL", "LATENCY"}),
    "forensics": frozenset({"INCIDENT", "CHAOS", "REJECTION"}),
    "risk": frozenset({"CAPACITY", "RESEARCH"}),
    "evidence": frozenset({"MANIFEST", "DATASET", "OUTCOME"}),
}


@dataclass(frozen=True, slots=True)
class Dataset:
    title: str
    version: str
    member_ids: tuple[str, ...]
    cutoff: str
    purpose: str
    identity: DatasetIdentity
    evidence_event: str
    provenance: tuple[tuple[str, int], ...]


def register_dataset(
    lake: Lake,
    *,
    title: str,
    version: str,
    member_ids: tuple[str, ...],
    cutoff: str,
    code_hash: str,
    policy_hash: str,
    assumptions_hash: str,
    purpose: str,
    now: datetime | None = None,
) -> Dataset:
    """Admit observed, historical or synthetic data with explicit separation.

    Historical and synthetic benchmarks cannot masquerade as observed evidence.
    Data identity includes the exact ordered membership of the immutable subset.
    """
    stamp = utc(now or datetime.now(UTC))
    cutoff = utc(cutoff)
    if not title.strip() or not version.strip() or not 0 < len(member_ids) == len(set(member_ids)):
        raise ValueError("dataset title, version, unique nonempty membership required")
    if purpose not in {"OBSERVED_ONLY", "HISTORICAL_RESEARCH", "SYNTHETIC_TEST"}:
        raise ValueError("invalid purpose")
    if cutoff > stamp:
        raise ValueError("dataset cutoff is in the future")
    lake.verify()
    members = sorted((lake.get(i) for i in member_ids), key=lambda r: r.seq)
    provenance = Counter(str(r.body["provenance"]) for r in members)
    allowed = {
        "OBSERVED_ONLY": {"OBSERVED"},
        "HISTORICAL_RESEARCH": {"OBSERVED", "HISTORICAL"},
        "SYNTHETIC_TEST": {"SYNTHETIC"},
    }[purpose]
    if not set(provenance) <= allowed:
        raise IntegrityError("dataset provenance incompatible with declared purpose")
    if any(r.body["available"] > cutoff for r in members):
        raise IntegrityError("dataset includes future available information")
    if purpose == "OBSERVED_ONLY" and any(r.ingested > cutoff for r in members):
        raise IntegrityError("backfilled observation cannot enter decision-time dataset")
    ordered_ids = tuple(r.event_id for r in members)
    identity = DatasetIdentity(
        digest({"members": ordered_ids, "cutoff": cutoff, "purpose": purpose}),
        require_digest(code_hash),
        require_digest(policy_hash),
        require_digest(assumptions_hash),
    )
    body = {
        "title": title,
        "version": version,
        "members": ordered_ids,
        "cutoff": cutoff,
        "purpose": purpose,
        "identity": asdict(identity),
        "key": identity.key(),
        "provenance": tuple(sorted(provenance.items())),
    }
    source_id = digest([title, version])
    before = [r for r in lake.records(kind="DATASET") if r.body["source_id"] == source_id]
    if before:
        if digest(before[0].body["payload"]) != digest(body):
            raise IntegrityError("dataset version already bound to different members or assumptions")
        eid = before[0].event_id
    else:
        provenance_label = (
            "SYNTHETIC"
            if purpose == "SYNTHETIC_TEST"
            else ("OBSERVED" if purpose == "OBSERVED_ONLY" else "HISTORICAL")
        )
        eid = lake.append(
            [
                Event(
                    "DATASET",
                    "dataset-registry",
                    source_id,
                    title,
                    stamp,
                    stamp,
                    provenance_label,
                    body,
                )
            ],
            now=datetime.fromisoformat(stamp),
        )[0]
    return Dataset(
        title, version, ordered_ids, cutoff, purpose, identity, eid, tuple(sorted(provenance.items()))
    )


def reconstruct_dataset(lake: Lake, event_id: str) -> Dataset:
    lake.verify()
    event = lake.get(event_id)
    if event.body["kind"] != "DATASET":
        raise ValueError("not a dataset manifest")
    body = event.body["payload"]
    identity = DatasetIdentity(**body["identity"])
    members = tuple(body["members"])
    if (
        digest({"members": members, "cutoff": body["cutoff"], "purpose": body["purpose"]})
        != identity.dataset_hash
    ):
        raise IntegrityError("dataset hash mismatch")
    if body["key"] != identity.key():
        raise IntegrityError("dataset identity mismatch")
    records = [lake.get(i) for i in members]
    if any(r.seq >= event.seq for r in records):
        raise IntegrityError("dataset member did not precede the manifest")
    return Dataset(
        body["title"],
        body["version"],
        members,
        body["cutoff"],
        body["purpose"],
        identity,
        event_id,
        tuple((str(k), int(v)) for k, v in body["provenance"]),
    )


def publish_research_result(
    lake: Lake,
    *,
    experiment_id: str,
    dataset_event: str,
    criterion_hash: str,
    success: bool,
    metrics: dict[str, float],
    evidence_ids: tuple[str, ...],
    now: datetime | None = None,
) -> str:
    """Seal one result against a registered dataset and immutable result evidence."""
    import math

    if not experiment_id.strip() or not isinstance(success, bool) or not metrics:
        raise ValueError("result requires criterion outcome and metrics")
    if any(not math.isfinite(v) for v in metrics.values()):
        raise ValueError("research metrics must be finite")
    dataset = reconstruct_dataset(lake, dataset_event)
    require_digest(criterion_hash)
    if not evidence_ids or len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("separate unique outcome evidence required")
    for event_id in evidence_ids:
        record = lake.get(event_id)
        if record.body["kind"] not in {"OUTCOME", "COUNTERFACTUAL", "REPLICATION", "CHAOS"}:
            raise IntegrityError("result evidence must describe an actual measured outcome")
        if record.body["subject"] != experiment_id:
            raise IntegrityError("outcome evidence is about another experiment")
        if dataset.purpose == "OBSERVED_ONLY" and record.body["provenance"] != "OBSERVED":
            raise IntegrityError("cannot claim observed result from non-observed evidence")
    payload = {
        "dataset_event": dataset_event,
        "identity": dataset.identity.key(),
        "criterion_hash": criterion_hash,
        "success": success,
        "metrics": metrics,
        "evidence_ids": sorted(evidence_ids),
        "authority": "RESEARCH_ONLY",
    }
    prior = [r for r in lake.records(kind="RESEARCH") if r.body["source_id"] == experiment_id]
    if prior:
        if prior[0].body["payload"] != payload:
            raise IntegrityError("cannot rewrite a resolved experiment")
        return prior[0].event_id
    stamp = utc(now or datetime.now(UTC))
    provenance = {
        "OBSERVED_ONLY": "OBSERVED",
        "HISTORICAL_RESEARCH": "HISTORICAL",
        "SYNTHETIC_TEST": "SYNTHETIC",
    }[dataset.purpose]
    return lake.append(
        [
            Event(
                "RESEARCH",
                "research-results",
                experiment_id,
                experiment_id,
                stamp,
                stamp,
                provenance,
                payload,
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


@dataclass(frozen=True, slots=True)
class EvidenceReference:
    event_id: str
    kind: str
    provenance: str
    evidence_hash: str
    sequence: int


def product_manifest(
    lake: Lake,
    *,
    product: str,
    permitted_products: frozenset[str],
    through: int | None = None,
) -> dict[str, object]:
    """Metadata-only SDK boundary. Caller authorization is explicit, no raw payload export."""
    if product not in _PRODUCT_KINDS or product not in permitted_products:
        raise PermissionError("research product not authorized")
    head_seq, head_hash = lake.verify()
    if through is None:
        through = head_seq
    if not 0 <= through <= head_seq:
        raise ValueError("invalid historical boundary")
    records = lake.records(through=through)
    refs = [
        asdict(EvidenceReference(r.event_id, r.body["kind"], r.body["provenance"], r.digest, r.seq))
        for r in records
        if r.body["kind"] in _PRODUCT_KINDS[product]
    ]
    prefix_hash = records[-1].digest if records else "0" * 64
    return {
        "schema": "scorpion.evidence.sdk.v1",
        "product": product,
        "references": refs,
        "sequence": through,
        "prefix_hash": prefix_hash,
        "verified_current_head": head_hash,
        "manifest_hash": digest(refs),
        "research_only": True,
        "execution_authority": False,
    }
