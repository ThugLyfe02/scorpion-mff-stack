"""Offline HIVE canary: real receipt code exercised with only synthetic signals."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import CHANNELS, GUILD_ID
from .domain import RawDiscordMessage
from .hive_evidence import load_snapshot
from .hive_operations import LabTarget, LabTask, stage_lab
from .options_king_campaign import CaptureScope
from .options_king_receipts import CaptureJournal


def percentile_ns(values: list[int], fraction: float) -> int:
    if not values or not 0 < fraction <= 1:
        raise ValueError("invalid percentile")
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def run_canary(samples: int = 64) -> dict[str, object]:
    """No network, real IDs/credentials as inputs, agent execution or trade authority."""
    if type(samples) is not int or not 1 <= samples <= 4096:
        raise ValueError("synthetic sample count out of bounds")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    scope = CaptureScope(frozenset({"synthetic-canary"}), timedelta(seconds=30))

    def message(i: int, author: str = "synthetic-canary") -> RawDiscordMessage:
        source = start + timedelta(seconds=i)
        return RawDiscordMessage(
            f"synthetic-{i}", GUILD_ID, CHANNELS["options-king"], author,
            "synthetic canary data", source, source + timedelta(milliseconds=10),
        )

    with TemporaryDirectory() as folder:
        journal = CaptureJournal(Path(folder) / "receipts.db", scope, "synthetic-only")
        elapsed: list[int] = []
        for i in range(samples):
            before = time.perf_counter_ns()
            if journal.capture(message(i)) != "CAPTURED":
                raise RuntimeError("synthetic admission failed")
            elapsed.append(time.perf_counter_ns() - before)
        if journal.capture(message(0)) != "DUPLICATE":
            raise RuntimeError("duplicate escaped")
        if journal.capture(message(samples, "synthetic-not-approved")) != "REJECTED_SCOPE_OR_TIME":
            raise RuntimeError("scope violation")
        snapshot = load_snapshot(journal.path, start + timedelta(seconds=samples))
        if len(snapshot.receipts) != samples or snapshot.conflicts:
            raise RuntimeError("receipt reconciliation failed")
        with closing(sqlite3.connect(journal.path)) as db, db:
            db.execute("UPDATE raw_discord_events SET content='synthetic tamper'")
        detected = False
        try:
            load_snapshot(journal.path, start + timedelta(seconds=samples))
        except ValueError:
            detected = True
        if not detected:
            raise RuntimeError("tamper undetected")
        target = LabTarget("local-synthetic", True, True, True, True)
        # Declaration only, not proof of host sandboxing and not an agent invocation.
        proposal = stage_lab(
            target, LabTask.SYNTHETIC_CAPTURE, snapshot.digest, frozenset({target.identity})
        )
        return {
            "authority": "OBSERVATION_ONLY",
            "source": "SYNTHETIC_LOCAL",
            "samples": samples,
            "receipt_p50_ns": percentile_ns(elapsed, 0.5),
            "receipt_p95_ns": percentile_ns(elapsed, 0.95),
            "receipt_max_ns": max(elapsed),
            "deduplication": "PASS",
            "scope_filter": "PASS",
            "tamper_detection": "PASS",
            "snapshot_digest": snapshot.digest,
            "lab_disposition": proposal.disposition,
            "provider_connectivity": "NOT_TESTED",
        }


def main() -> None:
    print(json.dumps(run_canary(), sort_keys=True))


if __name__ == "__main__":
    main()
