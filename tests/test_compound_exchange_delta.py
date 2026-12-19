import json
from datetime import UTC, datetime

import pytest

from scorpion.compound.exchange import cursor, import_delta
from scorpion.compound.ledger import GENESIS, IntegrityError, Lake, digest, utc

NOW = datetime(2026, 1, 2, tzinfo=UTC)


def batch(start, previous, symbols, path, *, tip=None, head=None):
    records = []
    for seq, symbol in enumerate(symbols, start + 1):
        p = {
            "outcome_tag": "FAILED_HOLD",
            "case_kind": None,
            "lane": None,
            "morning_bucket": None,
            "float_known": False,
            "reported_pnl_pct": None,
            "regime": None,
            "regime_unknown": True,
            "negative_observation": True,
            "source_time_precision": "SESSION_DATE_ONLY",
            "outcome_scope": "HISTORICAL_RESEARCH_NOT_VERIFIED_PNL",
            "source_row_hash": digest(symbol),
            "authority": "RESEARCH_ONLY",
        }
        body = {
            "schema": "scorpion.research.exchange.v1",
            "kind": "STOCK_OBSERVATION",
            "source_id": digest({"session": "2026-01-01", "subject": symbol, "payload": p}),
            "subject": symbol,
            "session": "2026-01-01",
            "occurred": "2026-01-01T00:00:00.000000+00:00",
            "available": utc(NOW),
            "research_only": True,
            "payload": p,
            "payload_hash": digest(p),
        }
        h = digest({"sequence": seq, "body": body, "previous": previous})
        records.append({"sequence": seq, "previous": previous, "record_hash": h, "body": body})
        previous = h
    manifest = {
        "schema": "scorpion.research.delta.v2",
        "after_sequence": start,
        "after_hash": records[0]["previous"] if records else previous,
        "end_sequence": start + len(records),
        "end_hash": previous,
        "source_sequence": tip if tip is not None else start + len(records),
        "source_head": head or previous,
        "research_only": True,
        "execution_authority": False,
        "records": records,
    }
    path.write_text(json.dumps({**manifest, "batch_hash": digest(manifest)}))
    return previous


def test_incremental_exchange_gap_replay_tamper(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    head = batch(0, GENESIS, ["ABC"], first)
    end = batch(1, head, ["XYZ"], second)
    with pytest.raises(IntegrityError):
        import_delta(lake, second, stream="stock", now=NOW)
    assert lake.head()[0] == 0
    assert import_delta(lake, first, stream="stock", now=NOW)["inserted"] == 1
    assert cursor(lake, "stock") == (1, head)
    assert import_delta(lake, second, stream="stock", now=NOW)["inserted"] == 1
    assert cursor(lake, "stock") == (2, end)
    assert import_delta(lake, first, stream="stock", now=NOW)["status"] == "REPLAY"
    assert len(lake.records(kind="STOCK_OBSERVATION")) == 2
    assert all(r.body["provenance"] == "HISTORICAL" for r in lake.records(kind="STOCK_OBSERVATION"))
    broken = json.loads(second.read_text())
    broken["records"][0]["body"]["subject"] = "HACK"
    second.write_text(json.dumps(broken))
    with pytest.raises(IntegrityError):
        import_delta(lake, second, stream="stock", now=NOW)
    assert cursor(lake, "stock") == (2, end)
    lake.verify()


def test_future_observation_rolls_back_whole_delta(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    source = tmp_path / "batch.json"
    batch(0, GENESIS, ["ABC", "XYZ"], source)
    with pytest.raises(ValueError):
        import_delta(lake, source, stream="stock", now=datetime(2025, 1, 1, tzinfo=UTC))
    assert cursor(lake, "stock") == (0, GENESIS)
    assert lake.head()[0] == 0


def test_signed_consumer_ack_recovery_and_tamper(tmp_path):
    from scorpion.compound.spool import consume_pending
    from scorpion.compound.wire import position, publish, read_signed, signed, slot

    lake = Lake(tmp_path / "lake.sqlite")
    raw = tmp_path / "batch.json"
    end = batch(0, GENESIS, ["ABC"], raw)
    spool = tmp_path / "spool"
    path = slot(spool, "stock", "DELTA")
    key = b"m" * 32
    payload = json.loads(raw.read_text())
    publish(path, signed("stock", "DELTA", payload, b"f" * 32))
    with pytest.raises(ValueError, match="authentication"):
        consume_pending(lake, spool, stream="stock", key=key)
    assert cursor(lake, "stock") == (0, GENESIS)
    assert not slot(spool, "stock", "ACK").exists()
    path.unlink()
    publish(path, signed("stock", "DELTA", payload, key))
    assert consume_pending(lake, spool, stream="stock", key=key)["inserted"] == 1
    ack = slot(spool, "stock", "ACK")
    assert position(read_signed(ack, "stock", "ACK", key)) == (1, end)
    # Simulate lost ACK after durable commit. Regenerate from durable cursor.
    ack.unlink()
    assert consume_pending(lake, spool, stream="stock", key=key)["inserted"] == 0
    assert position(read_signed(ack, "stock", "ACK", key)) == (1, end)
    assert len(lake.records(kind="STOCK_OBSERVATION")) == 1
    publish(ack, signed("stock", "ACK", {"sequence": 100, "head": end}, key), replace=True)
    with pytest.raises(IntegrityError, match="ahead"):
        consume_pending(lake, spool, stream="stock", key=key)
