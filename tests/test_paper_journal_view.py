"""Writer-owned bytes avoid incremental trust in mutable on-disk prefixes."""
from __future__ import annotations

import contextlib
import hashlib
import time
from dataclasses import replace

import pytest

from scorpion.paper_journal_view import TrustedPaperJournalView
from scorpion.paper_venue import _durable_prefix
from scorpion.session_service import Journal, JournalError, journal_receipt_path


def durable(journal, seq):
    deadline = time.monotonic() + 5
    while journal.durable_sequence < seq and time.monotonic() < deadline:
        journal.check()
        time.sleep(0.001)
    assert journal.durable_sequence >= seq


def test_incremental_hash_and_decode_cost_counts_each_admitted_byte_once(tmp_path):
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    view = TrustedPaperJournalView(source)
    try:
        source.submit({"kind": "session_start"})
        for index in range(1_000):
            seq = source.submit({"kind": "market", "value": index})
        durable(source, seq)
        receipt, rows = view.read(source.path)
        assert receipt["records"] == 1_001 and len(rows) == 1
        for _ in range(25):
            assert view.read(source.path) == (receipt, rows)
        assert view.metrics.records_verified == 1_001
        assert view.metrics.bytes_hashed == source.path.stat().st_size
        seq = source.submit({"kind": "market_gap", "ticker": "XYZ"})
        durable(source, seq)
        receipt, rows = view.read(source.path)
        assert receipt["sha256"] == hashlib.sha256(source.path.read_bytes()).hexdigest()
        assert view.metrics.records_verified == 1_002 and view.metrics.records_retained == 2
        assert rows[-1]["kind"] == "market_gap"
        assert view.metrics.bytes_hashed == source.path.stat().st_size
        assert _durable_prefix(source.path)[0] == receipt
    finally:
        source.close()
    assert not source._durable_chunks
    with pytest.raises(JournalError, match="closed"):
        view.read(source.path)


def test_same_size_old_prefix_edit_plus_normal_append_cannot_change_trusted_evidence(tmp_path):
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    view = TrustedPaperJournalView(source)
    first = {"kind": "decision", "action": "schedule_entry", "value": "safe"}
    seq = source.submit(first)
    durable(source, seq)
    _, original_rows = view.read(source.path)
    original = source.path.read_bytes()
    source.path.write_bytes(original.replace(b"safe", b"evil"))
    seq = source.submit({"kind": "market", "value": 1})
    durable(source, seq)
    receipt, rows = view.read(source.path)
    assert rows == original_rows and rows[0]["value"] == "safe"
    assert receipt["sha256"] != hashlib.sha256(source.path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="identity mismatch"):
        _durable_prefix(source.path)
    with pytest.raises(JournalError, match="identity_mismatch"):
        source.close()
    assert not journal_receipt_path(source.path).exists()


@pytest.mark.parametrize("mutation", ["truncate", "replace", "missing"])
def test_active_path_replacement_truncation_missing_are_sticky_faults(tmp_path, mutation):
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    view = TrustedPaperJournalView(source)
    seq = source.submit({"kind": "session_start"})
    durable(source, seq)
    view.read(source.path)
    if mutation == "truncate":
        source.path.write_bytes(b"")
    else:
        saved = source.path.read_bytes()
        source.path.rename(tmp_path / "previous.jsonl")
        if mutation == "replace":
            source.path.write_bytes(saved)
    with pytest.raises(JournalError, match="journal_active_"):
        view.read(source.path)
    with pytest.raises(JournalError, match="journal_active_"):
        source.submit({"kind": "intent"})
    with pytest.raises(JournalError, match="journal_active_"):
        source.close()
    assert not journal_receipt_path(source.path).exists()


def test_durable_view_is_opt_in_writer_bound_and_detects_corrupt_delta(tmp_path, monkeypatch):
    default = Journal(tmp_path / "default.jsonl")
    with pytest.raises(JournalError, match="requires_active_writer"):
        TrustedPaperJournalView(default)
    default.close()
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    try:
        seq = source.submit({"kind": "session_start"})
        durable(source, seq)
        view = TrustedPaperJournalView(source)
        with pytest.raises(JournalError, match="path_mismatch"):
            view.read(tmp_path / "other.jsonl")
        original = source.durable_delta(0)
        corrupt = replace(original, chunks=(original.chunks[0].replace(b'"seq": 1', b'"seq": 2'),))
        monkeypatch.setattr(source, "durable_delta", lambda _: corrupt)
        with pytest.raises(JournalError, match="sequence_mismatch"):
            view.read(source.path)
        assert view.metrics.records_verified == 0
        corrupt = replace(original, sha256="a" * 64)
        with pytest.raises(JournalError, match="writer_identity_mismatch"):
            view.read(source.path)
        assert view.metrics.records_verified == 0
    finally:
        source.close()


def test_checkpoint_failure_after_fsync_never_publishes_durable_capability(tmp_path, monkeypatch):
    def fail(path, payload):
        raise OSError("synthetic checkpoint publication failure")

    monkeypatch.setattr("scorpion.session_service._write_checkpoint", fail)
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    source.submit({"kind": "intent"})
    with pytest.raises(JournalError, match="journal_writer:OSError"):
        source.close()
    assert source.durable_sequence == 0 and source._durable_chunks == []
    with pytest.raises(JournalError, match="journal_writer:OSError"):
        source.durable_delta(0)


def test_retained_bytes_and_semantic_rows_have_explicit_bounds(tmp_path, monkeypatch):
    source = Journal(tmp_path / "bytes.jsonl", retain_durable_view=True, max_bytes=120)
    try:
        seq = source.submit({"kind": "session_start"})
        durable(source, seq)
        with pytest.raises(JournalError, match="total_byte_bound"):
            source.submit({"kind": "market", "large": "x" * 200})
        delta = source.durable_delta(0)
        assert delta.bytes == sum(map(len, delta.chunks)) <= 120
    finally:
        source.close()
    monkeypatch.setattr("scorpion.paper_journal_view._MAX_RETAINED_RECORDS", 1)
    source = Journal(tmp_path / "rows.jsonl", retain_durable_view=True)
    try:
        source.submit({"kind": "session_start"})
        seq = source.submit({"kind": "intent"})
        durable(source, seq)
        with pytest.raises(JournalError, match="record_bound"):
            TrustedPaperJournalView(source).read(source.path)
    finally:
        with contextlib.suppress(JournalError):
            source.close()
