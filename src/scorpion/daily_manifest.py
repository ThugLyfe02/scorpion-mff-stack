from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from .evidence_room import build_evidence_room_snapshot


@dataclass(frozen=True, slots=True)
class DailyEvidenceManifest:
    market_date: str
    generated_ts_utc: str
    code_revision: str
    dataset_fingerprints: tuple[str, ...]
    policy_fingerprint: str
    evidence_room_hash: str
    previous_manifest_hash: str
    manifest_hash: str


def build_daily_manifest(
    db_path: str | Path,
    *,
    market_date: date,
    code_revision: str,
    dataset_fingerprints: tuple[str, ...],
    policy_fingerprint: str,
    previous_manifest_hash: str = "0" * 64,
    now: datetime | None = None,
) -> DailyEvidenceManifest:
    for name, v in (
        ("code_revision", code_revision),
        ("policy_fingerprint", policy_fingerprint),
        ("previous_manifest_hash", previous_manifest_hash),
    ):
        if not v.strip():
            raise ValueError(f"{name} required")
    room = build_evidence_room_snapshot(db_path, now=now)
    ts = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
    body = {
        "market_date": market_date.isoformat(),
        "generated_ts_utc": ts,
        "code_revision": code_revision,
        "dataset_fingerprints": sorted(set(dataset_fingerprints)),
        "policy_fingerprint": policy_fingerprint,
        "evidence_room_hash": room.snapshot_hash,
        "previous_manifest_hash": previous_manifest_hash,
    }
    mh = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return DailyEvidenceManifest(
        market_date.isoformat(),
        ts,
        code_revision,
        tuple(sorted(set(dataset_fingerprints))),
        policy_fingerprint,
        room.snapshot_hash,
        previous_manifest_hash,
        mh,
    )
