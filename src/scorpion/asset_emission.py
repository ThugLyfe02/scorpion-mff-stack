from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from .compounding_assets import record_knowledge_asset
from .fill_calibration import FillCalibrationReport
from .latency_value import LatencyValueReport


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def emit_latency_assets(
    path: str | Path, report: LatencyValueReport, *, campaign_id: str
) -> tuple[str, ...]:
    ids = []
    for item in report.marginal_values:
        payload: dict[str, object] = {
            "axis": item.axis.value,
            "faster_ms": item.faster_ms,
            "slower_ms": item.slower_ms,
            "mean_return_loss": item.mean_return_loss,
            "completed_trade_loss": item.completed_trade_loss,
            "certified_coverage_loss": item.certified_coverage_loss,
            "total_pnl_loss": str(item.total_pnl_loss),
        }
        evidence = _hash({"campaign_id": campaign_id, "payload": payload})
        ids.append(
            record_knowledge_asset(
                path,
                asset_kind="LATENCY_VALUE",
                subject_id=f"{campaign_id}:{item.axis.value}:{item.faster_ms}-{item.slower_ms}",
                evidence_hash=evidence,
                payload=payload,
            )
        )
    return tuple(ids)


def emit_fill_calibration_asset(
    path: str | Path, report: FillCalibrationReport, *, campaign_id: str
) -> str:
    payload = asdict(report)
    evidence = _hash({"campaign_id": campaign_id, "payload": payload})
    return record_knowledge_asset(
        path,
        asset_kind="FILL_CALIBRATION",
        subject_id=campaign_id,
        evidence_hash=evidence,
        payload=payload,
    )


def emit_counterfactual_asset(
    path: str | Path,
    *,
    campaign_id: str,
    baseline_fingerprint: str,
    candidate_fingerprint: str,
    deltas: dict[str, int | bool],
) -> str:
    payload: dict[str, object] = {
        "baseline_fingerprint": baseline_fingerprint,
        "candidate_fingerprint": candidate_fingerprint,
        "deltas": deltas,
    }
    evidence = _hash({"campaign_id": campaign_id, "payload": payload})
    return record_knowledge_asset(
        path,
        asset_kind="COUNTERFACTUAL",
        subject_id=campaign_id,
        evidence_hash=evidence,
        payload=payload,
    )
