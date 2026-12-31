"""Automatically produced diligence inventory from one verified ledger prefix.

Summaries deliberately omit subjects, source names, order details, credentials and
private messages. Public distribution still requires data-license review. Local
hashes establish continuity relative to a retained anchor, not external timestamping.
"""

from __future__ import annotations

import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .broker_truth import SOURCE as BROKER_TRUTH_SOURCE
from .broker_truth import inventory as broker_truth_inventory
from .calibration_observatory import SOURCE as CALIBRATION_SOURCE
from .calibration_observatory import inventory as calibration_inventory
from .capacity_observatory import SOURCE as CAPACITY_SOURCE
from .capacity_observatory import inventory as capacity_inventory
from .capital_preservation import SOURCE as PRESERVATION_SOURCE
from .capital_preservation import inventory as preservation_inventory
from .decision_attribution import SOURCE as ATTRIBUTION_SOURCE
from .decision_attribution import inventory as attribution_inventory
from .direction_replication import SOURCE as DIRECTION_REPLICATION_SOURCE
from .direction_replication import inventory as direction_replication_inventory
from .execution_genome import SOURCE as GENOME_SOURCE
from .execution_genome import inventory as genome_inventory
from .execution_trials import SOURCE as TRIAL_SOURCE
from .execution_trials import inventory as trial_inventory
from .execution_truth import SOURCE as TRUTH_SOURCE
from .execution_truth import inventory as truth_inventory
from .failure_replay import SOURCE as REPLAY_FAILURE_SOURCE
from .failure_replay import inventory as failure_replay_inventory
from .forward_exchange import KIND as FORWARD_KIND
from .forward_exchange import inventory as forward_inventory
from .ledger import GENESIS, IntegrityError, Lake, Record, canonical, digest
from .observatory import compare_campaigns
from .predictive_health import SOURCE as HEALTH_SOURCE
from .predictive_health import inventory as health_inventory
from .predictive_trials import SOURCE as PREDICTION_SOURCE
from .predictive_trials import inventory as prediction_inventory
from .regime_memory import SOURCE as REGIME_MEMORY_SOURCE
from .regime_memory import inventory as regime_memory_inventory
from .registered import SOURCE
from .research_admission import inventory as admission_inventory
from .research_admission import relevant as admission_relevant
from .research_frontier import SOURCE as FRONTIER_SOURCE
from .research_frontier import inventory as frontier_inventory
from .research_lineage import inventory as lineage_inventory
from .research_lineage import relevant as lineage_relevant
from .stock_review_projection import KINDS as PROJECTION_KINDS
from .stock_review_projection import projections
from .yield_exchange import SOURCE as YIELD_SOURCE
from .yield_exchange import inventory as yield_inventory


def inventory(
    lake: Lake,
    *,
    retained_anchor: tuple[int, str] | None = None,
) -> dict[str, Any]:
    anchor = lake.verify(retained_anchor)
    last = None
    previous = GENESIS
    sequence = 0
    counts: Counter[tuple[str, str]] = Counter()
    days: dict[str, Counter[str]] = defaultdict(Counter)
    stock_units: dict[tuple[str, str], set[bool]] = defaultdict(set)
    registrations: dict[str, dict[str, Any]] = {}
    registration_payloads: dict[str, dict[str, Any]] = {}
    comparable: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    stock_captures: dict[tuple[str, str], dict[str, Any]] = {}
    seals: dict[str, str] = {}
    reports: dict[str, dict[str, Any]] = {}
    trial_records: list[Record] = []
    genome_records: list[Record] = []
    truth_records: list[Record] = []
    capacity_records: list[Record] = []
    frontier_records: list[Record] = []
    failure_replay_records: list[Record] = []
    regime_memory_records: list[Record] = []
    calibration_records: list[Record] = []
    broker_truth_records: list[Record] = []
    prediction_records: list[Record] = []
    health_records: list[Record] = []
    attribution_records: list[Record] = []
    preservation_records: list[Record] = []
    projection_records: list[Record] = []
    forward_records: list[Record] = []
    yield_records: list[Record] = []
    lineage_records: list[Record] = []
    admission_records: list[Record] = []
    direction_replication_records: list[Record] = []
    source_receipts: dict[str, Counter[str]] = defaultdict(Counter)
    with lake.connection() as db:
        db.execute("BEGIN")
        for row in db.execute(
            "SELECT * FROM compound_events WHERE seq<=? ORDER BY seq", (anchor[0],)
        ):
            r = Lake._record(row)
            sequence += 1
            if r.seq != sequence:
                raise IntegrityError("inventory sequence gap")
            r.verify(previous)
            previous = r.digest
            last = r
            b = r.body
            kind, provenance = b["kind"], b["provenance"]
            p = b["payload"]
            counts[(kind, provenance)] += 1
            days[r.ingested[:10]][provenance] += 1
            if b["source"] == DIRECTION_REPLICATION_SOURCE:
                direction_replication_records.append(r)
            if admission_relevant(r):
                admission_records.append(r)
            if lineage_relevant(r):
                lineage_records.append(r)
            if b["source"].startswith(YIELD_SOURCE):
                yield_records.append(r)
            if kind == FORWARD_KIND:
                forward_records.append(r)
            if kind in PROJECTION_KINDS:
                projection_records.append(r)
            if b["source"] == REPLAY_FAILURE_SOURCE:
                failure_replay_records.append(r)
            if b["source"] == REGIME_MEMORY_SOURCE:
                regime_memory_records.append(r)
            if b["source"] == CAPACITY_SOURCE:
                capacity_records.append(r)
            if b["source"] == FRONTIER_SOURCE:
                frontier_records.append(r)
            if b["source"] == CALIBRATION_SOURCE:
                calibration_records.append(r)
            if b["source"] == BROKER_TRUTH_SOURCE:
                broker_truth_records.append(r)
            if b["source"] == PREDICTION_SOURCE:
                prediction_records.append(r)
            if b["source"] == PRESERVATION_SOURCE:
                preservation_records.append(r)
            if b["source"] == ATTRIBUTION_SOURCE:
                attribution_records.append(r)
            if b["source"] == HEALTH_SOURCE:
                health_records.append(r)
            if b["source"] == TRUTH_SOURCE:
                truth_records.append(r)
            if b["source"] == GENOME_SOURCE:
                genome_records.append(r)
            if b["source"] == TRIAL_SOURCE:
                trial_records.append(r)
            if b["source"] == SOURCE:
                if kind == "CAMPAIGN_REGISTRATION":
                    registration_payloads[r.event_id] = p
                    registrations[r.event_id] = {
                        "registration_id": r.event_id,
                        "interval": p["interval"],
                        "settlement_cutoff": p["settlement_cutoff"],
                        "requirements": p["requirements"],
                        "producer_code_hash": p["policy"]["code_hash"],
                        "verifier_hash": p["verifier_hash"],
                    }
                elif kind == "CAMPAIGN_SEAL":
                    rid = p["registration_id"]
                    if rid not in registrations or rid in seals:
                        raise IntegrityError("orphaned or duplicate campaign seal")
                    seals[rid] = r.event_id
                elif kind == "CAMPAIGN_EVIDENCE":
                    rid = p["registration_id"]
                    if (
                        rid not in seals
                        or rid in reports
                        or p["seal_id"] != seals[rid]
                        or p["execution_authority"] is not False
                        or p["promotion_authority"] is not False
                    ):
                        raise IntegrityError("unlinked campaign evidence in inventory")
                    comparable.append((rid, r.event_id, registration_payloads[rid], p))
                    reports[rid] = {
                        "evidence_id": r.event_id,
                        "seal_id": seals[rid],
                        "status": p["status"],
                        "eligible_signals": p["eligible_signals"],
                        "scored": p["scored"],
                        "missing": p["missing"],
                        "coverage": p["coverage"],
                        "worst_case_missing_adjusted_improvement": p[
                            "worst_case_missing_adjusted_improvement"
                        ],
                        "local_liveness": p["observation_coverage"]["complete"],
                        "verified_execution_grids": p["execution_evidence"]["verified_grids"],
                        "gates": p["gates"],
                    }
            elif kind == "STOCK_OBSERVATION" and provenance == "HISTORICAL":
                # Historical rows are not independent trials; count conservative symbol-days.
                stock_units[(b["occurred"][:10], b["subject"])].add(
                    p.get("negative_observation") is True
                )
            elif kind == "STOCK_CAPTURE" and provenance == "HISTORICAL":
                key = (digest(b["source"]), p["session"])
                unit = stock_captures.setdefault(
                    key, {"receipts": 0, "has_observations": False, "artifact_states": set()}
                )
                unit["receipts"] += 1
                unit["has_observations"] |= bool(p["observation_ids"])
                artifacts = p["source_artifacts"]
                unit["artifact_states"].add(
                    "UNDECLARED"
                    if artifacts is None
                    else "CURRICULUM_ABSENT"
                    if artifacts["curriculum"] is None
                    else "CURRICULUM_PRESENT"
                )
            if kind in {"QUOTE", "SIGNAL", "REJECTION", "OBSERVATION_CHECKPOINT", "INCIDENT"}:
                source_receipts[digest(b["source"])][kind + ":" + provenance] += 1
        db.commit()
    if ((last.seq, last.digest) if last else (0, GENESIS)) != anchor:
        raise IntegrityError("evidence inventory prefix changed")
    campaigns = [
        {
            **value,
            **reports.get(
                key,
                {
                    "status": "SEALED_UNSETTLED" if key in seals else "REGISTERED_UNSETTLED",
                    "seal_id": seals.get(key),
                    "evidence_id": None,
                },
            ),
        }
        for key, value in registrations.items()
    ]
    result = {
        "schema": "scorpion.evidence-room.v1",
        "ledger_anchor": list(anchor),
        "latest_ingestion": last.ingested if last else None,
        "retained_anchor": list(retained_anchor) if retained_anchor else None,
        "continuity": "MATCHED_RETAINED_NONEMPTY_ANCHOR"
        if retained_anchor and retained_anchor[0] > 0
        else "LOCAL_CHAIN_ONLY",
        "timestamp_scope": "LOCAL_CLOCK_UNATTESTED",
        "records_by_kind_and_provenance": [
            {"kind": k, "provenance": p, "count": n} for (k, p), n in sorted(counts.items())
        ],
        "ingestion_days_utc": [{"day": d, "counts": dict(v)} for d, v in sorted(days.items())],
        "source_inventory": [
            {"source_hash": s, "counts": dict(v)} for s, v in sorted(source_receipts.items())
        ],
        "registered_campaigns": campaigns,
        "research_observatory": compare_campaigns(comparable),
        "prospective_execution_trials": trial_inventory(tuple(trial_records)),
        "liquidity_execution_genome": genome_inventory(genome_records),
        "independent_execution_truth": truth_inventory(truth_records, reports),
        "displayed_capacity": capacity_inventory(capacity_records, truth_records),
        "regime_memory": regime_memory_inventory(regime_memory_records, reports),
        "execution_failure_replay": failure_replay_inventory(
            failure_replay_records, frontier_records, truth_records
        ),
        "failure_research_frontier": frontier_inventory(
            [*truth_records, *calibration_records, *broker_truth_records, *frontier_records]
        ),
        "paper_broker_truth": broker_truth_inventory(broker_truth_records),
        "calibration_observatory": calibration_inventory(calibration_records, prediction_records),
        "prospective_predictive_trials": prediction_inventory(prediction_records),
        "predictive_health": health_inventory(prediction_records, health_records),
        "decision_attribution": attribution_inventory(prediction_records, attribution_records),
        "capital_preservation": preservation_inventory(
            prediction_records, attribution_records, health_records, preservation_records
        ),
        "forward_knowledge_imports": forward_inventory(forward_records),
        "cross_system_evidence_yield": yield_inventory(yield_records, forward_records),
        "research_lineage": lineage_inventory(lineage_records),
        "research_admission": admission_inventory(admission_records),
        "direction_arithmetic_replication": direction_replication_inventory(
            prediction_records + direction_replication_records
        ),
        "stock_review_projections": projections(projection_records),
        "historical_stock_capture_sessions": [
            {
                "source_hash": key[0],
                "session": key[1],
                "receipts": value["receipts"],
                "zero_supplied_outcomes": not value["has_observations"],
                "artifact_states": sorted(value["artifact_states"]),
            }
            for key, value in sorted(stock_captures.items())
        ],
        "retrospective_certificates": sum(
            n for (k, _), n in counts.items() if k == "CAMPAIGN_CERTIFICATE"
        ),
        "historical_stock_symbol_days": len(stock_units),
        "historical_stock_negative_symbol_days": sum(True in v for v in stock_units.values()),
        "historical_stock_negative_disagreement_symbol_days": sum(
            len(v) > 1 for v in stock_units.values()
        ),
        "external_broker_pnl_verified": False,
        "exchange_completeness_verified": False,
        "execution_authority": False,
        "promotion_authority": False,
    }
    return {**result, "inventory_hash": digest(result)}


def publish_inventory(
    lake: Lake,
    directory: Path,
    *,
    retained_anchor: tuple[int, str] | None = None,
) -> dict[str, Any]:
    """Atomically publish a complete immutable disclosure artifact, idempotent by hash."""
    result = inventory(lake, retained_anchor=retained_anchor)
    return publish_report(result, directory)


def publish_report(result: dict[str, Any], directory: Path) -> dict[str, Any]:
    if digest({k: v for k, v in result.items() if k != "inventory_hash"}) != result["inventory_hash"]:
        raise IntegrityError("inventory hash mismatch")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = directory / f"evidence-{result['inventory_hash']}.json"
    contents = (canonical(result) + "\n").encode()
    fd, temporary = tempfile.mkstemp(prefix=".evidence-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contents)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(temporary, destination)
        except FileExistsError:
            if destination.read_bytes() != contents:
                raise IntegrityError("immutable evidence room publication changed") from None
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        os.unlink(temporary)
    return {
        "path": str(destination),
        "inventory_hash": result["inventory_hash"],
        "ledger_anchor": result["ledger_anchor"],
        "campaigns": len(result["registered_campaigns"]),
        "continuity": result["continuity"],
        "execution_authority": False,
    }
