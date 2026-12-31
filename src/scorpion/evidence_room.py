from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from .compounding_assets import summarize_assets
from .stage_trace import load_stage_latency_report


@dataclass(frozen=True, slots=True)
class EvidenceRoomSnapshot:
    generated_ts_utc: str
    asset_ledger: dict[str, object]
    latency: dict[str, object]
    snapshot_hash: str


def build_evidence_room_snapshot(
    db_path: str | Path, *, now: datetime | None = None
) -> EvidenceRoomSnapshot:
    assets = summarize_assets(db_path)
    latency = load_stage_latency_report(db_path)
    ts = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
    body = {"generated_ts_utc": ts, "asset_ledger": asdict(assets), "latency": asdict(latency)}
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return EvidenceRoomSnapshot(ts, asdict(assets), asdict(latency), digest)
