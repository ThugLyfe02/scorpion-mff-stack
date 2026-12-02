"""Incremental, in-process evidence from a trusted active journal writer.

This capability cannot be serialized, resumed, or reconstructed from a sidecar.
It authenticates exact admitted bytes after durable publication. Standalone file
readers must still hash every byte; mutable file metadata is not a hash proof.
"""
from __future__ import annotations

import hashlib
import io
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .causal_features import PaperIntentFeatureReport, paper_features_from_records
from .session_service import Journal, JournalError, decode_paper_record

_MAX_RETAINED_RECORDS = 10_000


@dataclass(frozen=True, slots=True)
class JournalViewMetrics:
    records_verified: int
    bytes_hashed: int
    records_retained: int
    reads: int


class TrustedPaperJournalView:
    """Single-consumer cache bound to one active, explicitly opted-in writer.

    Each new byte is SHA-256 hashed once and every record framing/sequence checked
    once. Market records not used by dispatch are then discarded from this view.
    The writer retains the original bounded immutable byte stream until close.
    """

    def __init__(self, source: Journal) -> None:
        if not isinstance(source, Journal) or not source.retain_durable_view:
            raise JournalError("trusted_view_requires_active_writer")
        self._source = source
        self._digest = hashlib.sha256()
        self._chunks = 0
        self._count = 0
        self._bytes = 0
        self._retained: tuple[dict[str, object], ...] = ()
        self._receipt: dict[str, object] | None = None
        self._features: PaperIntentFeatureReport | None = None
        self._reads = 0

    @property
    def metrics(self) -> JournalViewMetrics:
        return JournalViewMetrics(self._count, self._bytes, len(self._retained), self._reads)

    def read(self, path: Path) -> tuple[dict[str, object], tuple[dict[str, object], ...]]:
        if path != self._source.path:
            raise JournalError("trusted_view_path_mismatch")
        delta = self._source.durable_delta(self._chunks)
        digest = self._digest.copy()
        count, size = self._count, self._bytes
        retained = list(self._retained)
        for chunk in delta.chunks:
            digest.update(chunk)
            size += len(chunk)
            for line in io.BytesIO(chunk):
                if not line.endswith(b"\n"):
                    raise JournalError("journal_incomplete_record")
                row = decode_paper_record(line)
                count += 1
                if type(row.get("seq")) is not int or row["seq"] != count:
                    raise JournalError("journal_sequence_mismatch")
                if (
                    count == 1 or row.get("kind") in {
                        "intent", "conditional_exit_intent", "session_end", "latch",
                        "market_gap", "market_withdrawal",
                    }
                    or row.get("action") in {
                        "schedule_entry", "blocked:conflicting_signal_create",
                    }
                    or row.get("reason") == "blocked:no_trade_latch"
                ):
                    if len(retained) >= _MAX_RETAINED_RECORDS:
                        raise JournalError("trusted_view_record_bound")
                    retained.append(row)
        if (
            delta.chunks_total != self._chunks + len(delta.chunks)
            or (count, size, digest.hexdigest()) != (delta.records, delta.bytes, delta.sha256)
        ):
            raise JournalError("trusted_view_writer_identity_mismatch")
        if not count:
            raise JournalError("trusted_view_no_durable_records")
        self._reads += 1
        if self._receipt is None or delta.chunks:
            self._digest, self._chunks = digest, delta.chunks_total
            self._count, self._bytes = count, size
            self._retained = tuple(retained)
            self._receipt = {
                "schema": "scorpion.paper-intent-journal-receipt.v1",
                "authority": "PAPER_INTENT_ONLY", "records": count,
                "bytes": size, "sha256": digest.hexdigest(),
            }
            self._features = None
        # Public callers cannot alter an authenticated cache through nested dicts.
        return deepcopy(self._receipt), deepcopy(self._retained)

    def features(self) -> PaperIntentFeatureReport:
        if self._receipt is None:
            raise JournalError("trusted_view_not_read")
        if self._features is None:
            self._features = paper_features_from_records(self._receipt, self._retained)
        return deepcopy(self._features)
