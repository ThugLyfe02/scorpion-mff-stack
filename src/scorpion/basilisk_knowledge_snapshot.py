"""Portable offline research snapshots; hashes are not signatures or evidence custody."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

from .basilisk_assessment import Assessment


def snapshot(assessment: Assessment) -> bytes:
    """Serialize a deterministic assessment without operational permissions."""
    return json.dumps(
        {
            "schema": "scorpion.basilisk.assessment.v1",
            "authority": "RESEARCH_ONLY",
            "assessment": asdict(assessment),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def snapshot_digest(assessment: Assessment) -> str:
    return hashlib.sha256(snapshot(assessment)).hexdigest()


def matches_snapshot(raw: bytes, assessment: Assessment, expected_digest: str) -> bool:
    """Verify exact canonical bytes against an independently retained digest."""
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("snapshot size")
    if len(expected_digest) != 64 or any(
        c not in "0123456789abcdef" for c in expected_digest
    ):
        raise ValueError("snapshot digest")
    return hashlib.sha256(raw).hexdigest() == expected_digest and raw == snapshot(assessment)
