from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scorpion.paper_venue import PaperDeliveryError, VerifiedPrefixReader, _durable_prefix
from scorpion.paper_venue_hints import VenueHints, _message
from scorpion.session_service import journal_checkpoint_path, journal_identity_bytes


def _publish(path: Path, raw: bytes) -> None:
    path.write_bytes(raw)
    journal_checkpoint_path(path).write_text(json.dumps(journal_identity_bytes(raw)))


def test_incremental_prefix_cache_rehashes_old_bytes_and_decodes_only_tail(tmp_path):
    path = tmp_path / "capture"
    first = b'{"seq":1,"kind":"session_start"}\n'
    second = first+b'{"seq":2,"kind":"intent"}\n'
    _publish(path, first)
    cache = VerifiedPrefixReader(path)
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 1
    _publish(path, second)
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 2
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 2
    # Even a recomputed checkpoint cannot legitimize a historical rewrite.
    _publish(path, second.replace(b"session_start", b"session_fault"))
    with pytest.raises(PaperDeliveryError, match="previous durable"):
        _durable_prefix(path, cache)
    _publish(path, first)
    with pytest.raises(PaperDeliveryError, match="regressed"):
        _durable_prefix(path, cache)


def test_prefix_cache_rejects_malformed_tail_even_with_matching_hash(tmp_path):
    path = tmp_path / "capture"
    first = b'{"seq":1}\n'
    _publish(path, first)
    cache = VerifiedPrefixReader(path)
    receipt, _ = _durable_prefix(path, cache)
    raw = first+b'{"seq":3}\n'
    path.write_bytes(raw)
    journal_checkpoint_path(path).write_text(json.dumps({
        **receipt, "records": 2, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
    }))
    with pytest.raises(PaperDeliveryError, match="sequence"):
        _durable_prefix(path, cache)


def test_stream_hint_coalescence_retains_racing_generation_and_no_payload():
    hints = VenueHints()
    hints.signal("connected")
    prior = hints.snapshot()
    for _ in range(1000):
        hints.signal("update")
    hints.signal("disconnected")
    later = hints.snapshot()
    assert later.generation == prior.generation+1001
    assert later.updates == 1000 and later.disconnects == 1 and not later.connected
    assert _message(b'{"stream":"trade_updates","data":{"event":"fill"}}')["stream"] == (
        "trade_updates"
    )
    with pytest.raises(ValueError, match="bound"):
        _message(b"x"*(256*1024+1))


def test_strict_csv_normalization_preserves_receipt_time_and_explicit_zero():
    from scorpion.paper_source_normalization import normalize_fee_csv, normalize_quote_csv

    fees = b"venue_order_id,fees_usd,rebates_usd\norder-1,0,0.05\n"
    assert normalize_fee_csv(fees) == [{
        "venue_order_id": "order-1", "fees_usd": "0", "rebates_usd": "0.05",
    }]
    with pytest.raises(ValueError):
        normalize_fee_csv(fees+b"order-1,0.01,0\n")
    with pytest.raises(ValueError):
        normalize_fee_csv(b"venue_order_id,fees_usd,rebates_usd\norder-1,,0\n")
    quotes = (
        b"quote_id,ticker,event_ts_utc,received_ts_utc,kind,bid,ask\n"
        b"q1,XYZ,2026-11-24T15:00:00Z,2026-11-24T15:00:01Z,QUOTE,10.0,10.1\n"
        b"q2,XYZ,2026-11-24T15:00:02Z,2026-11-24T15:00:02Z,GAP,,\n"
    )
    rows = normalize_quote_csv(quotes)
    assert rows[0]["received_ts_utc"] == "2026-11-24T15:00:01+00:00"
    assert rows[1]["bid"] is None
    with pytest.raises(ValueError):
        normalize_quote_csv(quotes+b"q3,XYZ,2026-11-24T14:59:00Z,"
                            b"2026-11-24T15:00:03Z,QUOTE,10,11\n")


def test_paired_delay_decay_uses_same_complete_routes_and_equal_days():
    from datetime import date

    from scorpion.paper_research_closeout import Opportunity, paired_decay

    a, b = date(2026, 11, 24), date(2026, 11, 25)
    rows = (
        Opportunity(a, "a", (20.0, 8.0, 3.0), False),
        Opportunity(a, "b", (30.0, 10.0, 5.0), True),
        Opportunity(b, "c", (15.0, 5.0, 1.0), True),
        Opportunity(b, "d", (1000.0, None, 1000.0), False),
    )
    count, days, values, crossing = paired_decay(rows, (0, 30, 60))
    assert (count, days, values, crossing) == (3, 2, (20, 7, 2.5), 30)


def test_fill_forecast_embargo_and_missing_target_preserved():
    from datetime import UTC, date, datetime

    from scorpion.paper_research_closeout import FillSample, walk_forward_fill

    days = [date(2026, 11, i) for i in (9, 10, 12, 13, 16, 17, 20, 23)]
    samples = tuple(FillSample(
        day, str(i), "INITIAL", "TIGHT",
        datetime(day.year, day.month, day.day, 21, tzinfo=UTC), True,
    ) for i, day in enumerate(days[:5]))
    samples += (
        FillSample(days[5], "late", "INITIAL", "TIGHT",
                   datetime(2026, 11, 23, 21, tzinfo=UTC), False),
        FillSample(days[6], "unknown", "INITIAL", "TIGHT", None, None),
        FillSample(days[7], "test", "INITIAL", "TIGHT", None, None),
    )
    forecasts = walk_forward_fill(samples, minimum_prior_sessions=5)
    last = forecasts[-1]
    assert last.prior_sessions == 5 and last.group_sessions == 5
    assert last.baseline_probability == pytest.approx(6/7)
    assert last.challenger_probability == pytest.approx((5*6/7+5)/10)
    assert last.observed_target is None
    with pytest.raises(ValueError, match="duplicate"):
        walk_forward_fill(samples+samples[:1], minimum_prior_sessions=5)


def test_sqlite_upstream_wal_patch_gate():
    from scorpion.paper_storage_safety import sqlite_wal_patch_supported

    for version in ((3, 44, 5), (3, 50, 6), (3, 51, 2), (3, 52, 0)):
        assert not sqlite_wal_patch_supported(version)
    for version in ((3, 44, 6), (3, 50, 7), (3, 51, 3), (3, 53, 0)):
        assert sqlite_wal_patch_supported(version)
