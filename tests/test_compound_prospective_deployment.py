from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest

from scorpion.compound.certification import CampaignRequirements, audit_campaign, certify_campaign
from scorpion.compound.deployment import (
    publish_bundle,
    read_health,
    run_campaign_service,
    verify_bundle,
)
from scorpion.compound.ledger import Event, IntegrityError, Lake, utc
from scorpion.compound.live_quotes import LiveQuoteRecorder, QuoteFeedPolicy
from scorpion.compound.observer import stream_observations
from scorpion.compound.runtime_feed import RuntimeFeedPolicy, RuntimeSignalFeed
from scorpion.compound.supervisor import ResearchPolicy, Supervisor
from scorpion.config import CHANNELS
from scorpion.domain import EventKind, SignalEvent
from scorpion.store import Store

T = datetime(2026, 1, 2, 14, 0, tzinfo=UTC)
CONTRACT = "SPY|CALL|600|2026-01-16"
RAW = "SPY   260116C00600000"
RP = RuntimeFeedPolicy(
    "runtime-live", (CHANNELS["options-king"],), ("123",), (CONTRACT,), {CONTRACT: 0.01}
)
QP = QuoteFeedPolicy("opra-live", (RAW,), True)
POLICY = ResearchPolicy(RP.source, QP.source, "a" * 64)


def native_signal(
    store,
    uid,
    stamp=T,
    *,
    author="123",
    kind=EventKind.ENTRY,
    expiry=date(2026, 1, 16),
    strike=Decimal("600.00"),
):
    return store.append_signal(
        SignalEvent(
            uid,
            uid,
            kind,
            CHANNELS["options-king"],
            author,
            stamp,
            stamp,
            ticker="SPY",
            option_side="CALL",
            strike=strike,
            expiry=expiry,
            raw_text="PRIVATE DO NOT EXPORT",
            parser_version="test",
        )
    )


def quote_record(stamp, bid=100_000_000_000, ask=100_020_000_000, *, flags=0):
    ns = int(stamp.timestamp() * 1_000_000) * 1000
    return SimpleNamespace(
        instrument_id=42,
        publisher_id=30,
        ts_event=ns,
        ts_recv=ns,
        action="A",
        side="N",
        bid_px_00=bid,
        ask_px_00=ask,
        bid_sz_00=100,
        ask_sz_00=100,
        price=0,
        size=0,
        flags=flags,
    )


def test_real_runtime_schema_arm_scope_and_restart(tmp_path):
    store = Store(tmp_path / "runtime.sqlite")
    native_signal(store, "old", T - timedelta(seconds=1))
    lake = Lake(tmp_path / "evidence.sqlite")
    feed = RuntimeSignalFeed(lake, tmp_path / "runtime.sqlite", RP)
    assert feed.poll(now=T)["cursor"] == 1
    assert not lake.records(kind="SIGNAL")
    native_signal(store, "good", T)
    native_signal(store, "unauthorized", T, author="999")
    native_signal(store, "0dte", T, expiry=T.date())
    native_signal(store, "nonentry", T, kind=EventKind.AMBIGUOUS)
    native_signal(store, "other", T, strike=Decimal("601"))
    result = feed.poll(now=T)
    assert result["observed"] == 1 and result["rejected"] == 4
    (sig,) = lake.records(kind="SIGNAL")
    assert sig.body["subject"] == CONTRACT
    assert sig.body["payload"]["tick_size"] == 0.01
    assert "PRIVATE DO NOT EXPORT" not in str(lake.records())
    assert "999" not in str([r.body["payload"].get("author_id") for r in lake.records()])
    assert RuntimeSignalFeed(lake, tmp_path / "runtime.sqlite", RP).poll(now=T)["observed"] == 0
    with store.connect() as db:
        db.execute("UPDATE signal_events SET contract_key='corrupt' WHERE event_id='other'")
    with pytest.raises(IntegrityError, match="cursor"):
        feed.poll(now=T)
    assert len(lake.records(kind="SIGNAL")) == 1


def test_runtime_cursor_gap_is_atomic(tmp_path):
    runtime = tmp_path / "runtime.sqlite"
    store = Store(runtime)
    lake = Lake(tmp_path / "lake.sqlite")
    feed = RuntimeSignalFeed(lake, runtime, RP)
    feed.poll(now=T)
    for uid in ("one", "two", "three"):
        native_signal(store, uid)
    with store.connect() as db:
        db.execute("DELETE FROM signal_events WHERE event_id='two'")
    with pytest.raises(IntegrityError, match="gap"):
        feed.poll(now=T)
    assert not lake.records(kind="SIGNAL")


def test_native_quote_normalization_and_negative_observations(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    feed = LiveQuoteRecorder(lake, QP)
    with pytest.raises(IntegrityError, match="unmapped"):
        feed.record(quote_record(T), now=T)
    feed.map_symbol(42, RAW)
    original = quote_record(T)
    assert feed.record(original, now=T) == "QUOTE"
    assert feed.record(original, now=T + timedelta(seconds=100)) == "DUPLICATE"
    assert (
        feed.record(quote_record(T + timedelta(seconds=1), flags=4), now=T + timedelta(seconds=1))
        == "REJECTED"
    )
    assert (
        feed.record(quote_record(T + timedelta(seconds=2)), now=T + timedelta(seconds=100))
        == "REJECTED"
    )
    (q,) = lake.records(kind="QUOTE")
    assert q.body["subject"] == CONTRACT and q.body["payload"]["bid"] == 100
    assert q.body["payload"]["provider_fields"]["ts_event_ns"] == original.ts_event
    assert len(lake.records(kind="REJECTION")) == 2
    with pytest.raises(IntegrityError, match="outside"):
        feed.map_symbol(43, "QQQ   260116C00600000")
    with pytest.raises(ValueError):
        QuoteFeedPolicy("x", (RAW,), False).contracts()


def test_runtime_vendor_fixture_to_prospective_certificate(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    runtime = tmp_path / "runtime.sqlite"
    store = Store(runtime)
    signals = RuntimeSignalFeed(lake, runtime, RP)
    quotes = LiveQuoteRecorder(lake, QP)
    quotes.map_symbol(42, RAW)
    signals.poll(now=T - timedelta(seconds=2))
    quotes.record(
        quote_record(T - timedelta(seconds=1), 99_980_000_000, 100_000_000_000),
        now=T - timedelta(seconds=1),
    )
    quotes.record(quote_record(T), now=T)
    native_signal(store, "good")
    signals.poll(now=T)
    worker = Supervisor(lake, "p", POLICY, "worker")
    assert worker.step(now=T)["completed"] == 1
    quotes.record(quote_record(T + timedelta(milliseconds=250)), now=T + timedelta(milliseconds=250))
    quotes.record(
        quote_record(T + timedelta(seconds=10), 101_000_000_000, 101_020_000_000),
        now=T + timedelta(seconds=10),
    )
    assert worker.step(now=T + timedelta(seconds=15))["completed"] == 2
    # Workload fixture is explicitly isolated, not a live performance campaign.
    low_threshold = CampaignRequirements(1, 1, 1.0)
    audit = certify_campaign(lake, "p", POLICY, low_threshold, start=T, end=T + timedelta(seconds=1))
    assert audit["scored"] == 1 and audit["coverage"] == 1
    assert audit["status"] == "COVERAGE_AND_COMPARISON_GATES_MET"
    assert audit["worst_case_missing_adjusted_improvement"] > 0
    assert audit["promotion_authority"] is False
    assert len(lake.records(kind="CAMPAIGN_CERTIFICATE")) == 1
    assert len(lake.records(kind="COUNTERFACTUAL")[0].body["payload"]["alternatives"]) == 35


def test_missing_cases_count_against_certificate_without_queue(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    lake.append(
        [Event("SIGNAL", POLICY.signal_source, "one", CONTRACT, utc(T), utc(T), "OBSERVED", {})],
        now=T,
    )
    late = T + timedelta(seconds=2)
    lake.append(
        [Event("INCIDENT", "test", "after", CONTRACT, utc(late), utc(late), "SYNTHETIC", {})],
        now=late,
    )
    audit = audit_campaign(
        lake, "p", POLICY, CampaignRequirements(1, 1), start=T, end=T + timedelta(seconds=1)
    )
    assert audit["reasons"] == {"MISSING_CASE": 1}
    assert audit["worst_case_missing_adjusted_improvement"] == -0.75
    assert audit["status"] == "NOT_QUALIFIED"


def test_restore_bundle_detects_corrupted_bytes_and_wrong_anchor(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    s = utc(T)
    lake.append([Event("SIGNAL", "test", "s", CONTRACT, s, s, "SYNTHETIC", {})], now=T)
    anchor = lake.verify()
    published = publish_bundle(lake, tmp_path / "backups", retained_anchor=anchor)
    from pathlib import Path

    bundle = Path(published["path"])
    assert verify_bundle(bundle, retained_anchor=anchor)["independent_anchor_verified"]
    with pytest.raises(IntegrityError):
        verify_bundle(bundle, retained_anchor=(1, "b" * 64))
    with (bundle / "evidence.sqlite").open("ab") as f:
        f.write(b"corruption")
    with pytest.raises(IntegrityError, match="bytes"):
        verify_bundle(bundle)


def test_stdin_observer_real_newline_and_partial_frame(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    import json

    frame = json.dumps({"source_id": "a", "subject": "X", "occurred": utc(T), "payload": {}}).encode()
    assert stream_observations(lake, BytesIO(frame + b"\n"), source="s", kind="SIGNAL") == 1
    with pytest.raises(ValueError, match="partial"):
        stream_observations(lake, BytesIO(frame), source="s", kind="SIGNAL")


def test_service_stop_heartbeat_and_empty_bootstrap(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    runtime = tmp_path / "runtime.sqlite"
    Store(runtime)
    service = RuntimeSignalFeed(lake, runtime, RP)
    beat = tmp_path / "heartbeat.json"
    stop = tmp_path / "STOP"
    output = run_campaign_service(
        lake, service, "p", POLICY, worker="w", stop_file=stop, heartbeat=beat, iterations=1
    )
    assert output["iterations"] == 1 and output["state"] == "STOPPED"
    assert not read_health(beat, max_age_seconds=1)["healthy"]
    stop.touch()
    assert (
        run_campaign_service(
            lake, service, "p", POLICY, worker="w", stop_file=stop, heartbeat=beat, iterations=1
        )["iterations"]
        == 0
    )


def test_vendor_session_ack_stop_and_gap_failure(tmp_path):
    from scorpion.compound.live_quotes import consume_records

    class Mapping(SimpleNamespace):
        pass

    class Quote(SimpleNamespace):
        pass

    class Error(SimpleNamespace):
        pass

    class System(SimpleNamespace):
        pass

    lake = Lake(tmp_path / "lake.sqlite")
    recorder = LiveQuoteRecorder(lake, QP)
    stamp = datetime.now(UTC)
    frames = [
        System(code=1),
        Mapping(instrument_id=42, stype_in_symbol=RAW),
        System(code=0),
        Quote(**vars(quote_record(stamp))),
    ]
    kwargs = dict(
        mapping_type=Mapping,
        quote_type=Quote,
        error_type=Error,
        system_type=System,
        stop_file=tmp_path / "STOP",
    )
    counts = consume_records(recorder, frames, max_records=1, **kwargs)
    assert counts["quotes"] == counts["mapping"] == 1
    actions = [r.body["payload"]["action"] for r in lake.records(kind="OBSERVATION_CHECKPOINT")]
    assert actions == ["START", "HEARTBEAT", "STOP"]
    bad = LiveQuoteRecorder(lake, QP)
    with pytest.raises(IntegrityError, match="warning"):
        consume_records(bad, [System(code=2)], **kwargs)
    assert lake.records(kind="INCIDENT")[-1].body["payload"]["action"] == "FEED_INTERRUPTED"


def test_forged_scoring_with_valid_ledger_hash_is_detected(tmp_path):
    from dataclasses import replace

    lake = Lake(tmp_path / "lake.sqlite")
    quotes = LiveQuoteRecorder(lake, QP)
    quotes.map_symbol(42, RAW)
    quotes.record(
        quote_record(T - timedelta(seconds=1), 99_980_000_000, 100_000_000_000),
        now=T - timedelta(seconds=1),
    )
    quotes.record(quote_record(T), now=T)
    lake.append([Event("SIGNAL", RP.source, "s", CONTRACT, utc(T), utc(T), "OBSERVED", {})], now=T)
    worker = Supervisor(lake, "p", POLICY, "w")
    worker.step(now=T)
    quotes.record(
        quote_record(T + timedelta(seconds=10), 101_000_000_000, 101_020_000_000),
        now=T + timedelta(seconds=10),
    )
    # The legitimate worker would compute this result, but simulate buggy result code
    # publishing an altered numerical score on an otherwise totally valid chain.
    now = T + timedelta(seconds=15)
    claimed = worker.queue.claim("w", now=now)
    assert claimed is not None and claimed.stage == "SCORE"
    output = worker._score(claimed, now)
    forged = replace(output, payload={**output.payload, "paired_improvement": 99.0})
    worker.queue.finish(claimed, forged, now=now)
    lake.verify()
    with pytest.raises(IntegrityError, match="reported score"):
        audit_campaign(
            lake, "p", POLICY, CampaignRequirements(1, 1), start=T, end=T + timedelta(seconds=1)
        )


def test_idle_runtime_receipts_prove_polling_without_inventing_signals(tmp_path):
    runtime = tmp_path / "runtime.sqlite"
    Store(runtime)
    lake = Lake(tmp_path / "evidence.sqlite")
    feed = RuntimeSignalFeed(lake, runtime, RP)
    feed.poll(now=T)
    feed.poll(now=T + timedelta(seconds=1))
    feed.poll(now=T + timedelta(seconds=2))
    feed.poll(now=T + timedelta(seconds=31))
    checkpoints = [r.body["payload"] for r in lake.records(kind="OBSERVATION_CHECKPOINT")]
    assert [c["mode"] for c in checkpoints] == ["ARM_AT_TIP", "HEARTBEAT", "HEARTBEAT"]
    assert checkpoints[0]["caught_up"] is False
    assert all(c["caught_up"] is True for c in checkpoints[1:])
    assert not lake.records(kind="SIGNAL")
