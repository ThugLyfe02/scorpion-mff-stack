"""Exercise the stream fence and trusted writer capability at real dispatch seams."""
from __future__ import annotations

import json
import time

import pytest
from test_external_paper_delivery import (
    NOW,
    POLICY,
    _worker_fixture,
    adapter,  # noqa: F401 - shared pytest fixture
    ledger,  # noqa: F401 - shared pytest fixture
    live_prefix,
)

from scorpion.paper_journal_view import TrustedPaperJournalView
from scorpion.paper_trade_updates import PaperStreamGate
from scorpion.paper_venue import VerifiedPrefixReader, _durable_prefix, request_from_live_journal
from scorpion.session_service import Journal, JournalError


def test_worker_requires_stream_subscription_and_rest_after_disconnect(
    tmp_path, ledger, adapter, monkeypatch,  # noqa: F811 - pytest fixtures
):
    worker, remote, _, seq, row = _worker_fixture(tmp_path, ledger, adapter, monkeypatch)
    try:
        gate = PaperStreamGate()
        worker._stream_gate = gate
        worker.offer(seq, row)
        worker._process(worker._queue.get_nowait())
        assert remote["posts"] == 0
        gate.subscribed()
        assert not worker._gate()
        worker._maintain()
        assert worker._gate()
        gate.disconnected()
        gate.subscribed()
        assert not worker._gate()
        worker.offer(seq, row)
        worker._process(worker._queue.get_nowait())
        assert remote["posts"] == 0
        worker._maintain()
        worker.offer(seq, row)
        worker._process(worker._queue.get_nowait())
        assert remote["posts"] == 1
    finally:
        worker._audit.close()
    audit = [json.loads(line) for line in worker._audit_path.read_text().splitlines()]
    dispositions = [row for row in audit if row["kind"] == "worker_disposition"]
    assert len(dispositions) == 3
    assert [row["reason"] for row in dispositions[:2]] == [
        "trade_stream_reconciliation_required", "trade_stream_reconciliation_required",
    ]
    assert all(row["stream_ready"] is False for row in dispositions[:2])


def test_worker_fault_preserves_popped_candidate_without_inventing_nonexecution(
    tmp_path, ledger, adapter, monkeypatch,  # noqa: F811 - pytest fixtures
):
    worker, _, _, seq, row = _worker_fixture(tmp_path, ledger, adapter, monkeypatch)
    worker._audit.close()
    worker._audit_path = tmp_path / "fault-audit.jsonl"
    worker.offer(seq, row)
    monkeypatch.setattr(worker, "_maintain", lambda: None)
    monkeypatch.setattr(worker, "_shutdown", lambda: None)

    def fault(candidate):
        raise RuntimeError("synthetic unknown processing outcome")

    monkeypatch.setattr(worker, "_process", fault)
    with pytest.raises(ExceptionGroup, match="paper worker failed") as raised:
        worker._loop()
    assert any(isinstance(e, RuntimeError) and "synthetic" in str(e)
               for e in raised.value.exceptions)
    audit = [json.loads(line) for line in worker._audit_path.read_text().splitlines()]
    faults = [row for row in audit if row["kind"] == "worker_candidate_fault"]
    assert len(faults) == 1 and faults[0]["intent_seq"] == seq
    assert faults[0]["disposition_known"] is False
    assert not any(row["kind"] == "worker_disposition" for row in audit)


def test_dispatch_material_comes_only_from_trusted_durable_bytes(tmp_path, ledger):  # noqa: F811
    source_path = tmp_path / "synthetic.jsonl"
    seq = live_prefix(source_path)
    rows = [json.loads(line) for line in source_path.read_text().splitlines()]
    source = Journal(tmp_path / "active.jsonl", retain_durable_view=True)
    source.submit(rows[0])
    for index in range(100):
        source.submit({"kind": "market", "index": index})
    for row in rows[1:]:
        seq = source.submit(row)
    deadline = time.monotonic() + 5
    while source.durable_sequence < seq and time.monotonic() < deadline:
        time.sleep(0.001)
    assert source.durable_sequence == seq
    view = TrustedPaperJournalView(source)
    report = ledger[0].status(expected_head=ledger[1])
    kwargs = {"policy": POLICY, "now": NOW, "ledger_report": report}
    original = request_from_live_journal(source.path, seq, journal_view=view, **kwargs)
    assert request_from_live_journal(source.path, seq, **kwargs) == original
    receipt, returned = view.read(source.path)
    receipt["sha256"] = "a" * 64
    returned[-1]["ticker"] = "ABC"
    returned[-1]["quote_evidence"]["bid"] = "1.00"
    returned[1]["ticker"] = "ABC"
    features = view.features()
    features.rows[0].features["quantity"] = 1
    assert request_from_live_journal(source.path, seq, journal_view=view, **kwargs) == original
    source.path.write_bytes(source.path.read_bytes().replace(b'"ticker": "XYZ"',
                                                            b'"ticker": "ABC"'))
    assert request_from_live_journal(source.path, seq, journal_view=view, **kwargs) == original
    with pytest.raises(ValueError, match="identity mismatch"):
        request_from_live_journal(source.path, seq, **kwargs)
    fault = source.submit({"kind": "market_gap", "ticker": "XYZ"})
    deadline = time.monotonic() + 5
    while source.durable_sequence < fault and time.monotonic() < deadline:
        time.sleep(0.001)
    assert source.durable_sequence == fault
    with pytest.raises(ValueError, match="continuity conflict"):
        request_from_live_journal(source.path, seq, journal_view=view, **kwargs)
    with pytest.raises(JournalError, match="identity_mismatch"):
        source.close()


def test_manual_parse_cache_defends_nested_rows_and_rejects_ambiguous_view(
    tmp_path, ledger,  # noqa: F811 - pytest fixture
):
    # The legacy full-byte hashing API stays available with equally isolated caches.
    source_path = tmp_path / "synthetic.jsonl"
    seq = live_prefix(source_path)
    reader = VerifiedPrefixReader(source_path)
    _, rows = _durable_prefix(source_path, reader)
    rows[-1]["quote_evidence"]["bid"] = "0.01"
    rows[1]["ticker"] = "ABC"
    kwargs = {"policy": POLICY, "now": NOW,
              "ledger_report": ledger[0].status(expected_head=ledger[1])}
    assert request_from_live_journal(source_path, seq, prefix_reader=reader, **kwargs) == (
        request_from_live_journal(source_path, seq, **kwargs)
    )
    source = Journal(tmp_path / "other.jsonl", retain_durable_view=True)
    try:
        with pytest.raises(ValueError, match="ambiguous journal"):
            request_from_live_journal(source_path, seq, prefix_reader=reader,
                                      journal_view=TrustedPaperJournalView(source), **kwargs)
    finally:
        source.close()


@pytest.mark.parametrize("setting", ["stream_hints", "enable_trade_updates"])
def test_both_stream_opt_ins_use_the_strict_reconciliation_fence(
    tmp_path, ledger, adapter, monkeypatch, setting,  # noqa: F811 - pytest fixtures
):
    from scorpion.paper_worker import SupervisedPaperWorker

    worker, remote, source, _, _ = _worker_fixture(tmp_path, ledger, adapter, monkeypatch)
    worker._audit.close()
    enabled = SupervisedPaperWorker(
        authorization=worker._authorization, risk_path=tmp_path / "risk.json",
        ledger_path=ledger[0].path, source=source, audit_path=tmp_path / "unused-audit.jsonl",
        latch_path=tmp_path / "synthetic", clock=lambda: remote["now"], **{setting: True},
    )
    assert enabled._stream_gate is not None and enabled._stream is not None
    enabled.heartbeat()
    assert not enabled._gate()
    assert not (tmp_path / "unused-audit.jsonl").exists()  # Construction starts no socket/worker.


def test_worker_shutdown_still_runs_when_candidate_trip_and_audit_all_fail(
    tmp_path, ledger, adapter, monkeypatch,  # noqa: F811 - pytest fixtures
):
    worker, _, _, seq, row = _worker_fixture(tmp_path, ledger, adapter, monkeypatch)
    worker._audit.close()
    worker._audit_path = tmp_path / "failure-audit.jsonl"
    worker.offer(seq, row)
    worker.offer(seq, row)
    called = []
    original_record = worker._record

    def record(kind, **fields):
        if kind in {"worker_candidate_fault", "worker_fault", "worker_disposition"}:
            raise OSError("synthetic audit failure")
        return original_record(kind, **fields)

    def process(candidate):
        raise RuntimeError("synthetic unknown processing outcome")

    def trip(reason):
        raise ValueError("synthetic trip failure")

    def flatten(error):
        if isinstance(error, BaseExceptionGroup):
            return [item for child in error.exceptions for item in flatten(child)]
        return [error]

    monkeypatch.setattr(worker, "_record", record)
    monkeypatch.setattr(worker, "_process", process)
    monkeypatch.setattr(worker, "_trip", trip)
    monkeypatch.setattr(worker, "_maintain", lambda: None)
    monkeypatch.setattr(worker, "_shutdown", lambda: called.append("shutdown"))
    with pytest.raises(ExceptionGroup, match="paper worker failed") as raised:
        worker._loop()
    assert called == ["shutdown"] and worker._queue.empty()
    failures = flatten(raised.value)
    assert any(isinstance(e, RuntimeError) for e in failures)
    assert any(isinstance(e, ValueError) for e in failures)
    assert sum(isinstance(e, OSError) for e in failures) == 3
