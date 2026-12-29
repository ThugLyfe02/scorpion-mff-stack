"""Receipt chain admission, independently reconstructed source position membership."""

import json
from datetime import UTC, datetime

import pytest

from scorpion.compound.capture_exchange import capture_cursor, consume_captures, import_capture_delta
from scorpion.compound.exchange import cursor, import_delta
from scorpion.compound.ledger import GENESIS, IntegrityError, Lake, digest, utc
from scorpion.compound.spool import consume_pending
from scorpion.compound.wire import publish, read_signed, signed, slot

T = datetime(2026, 12, 21, tzinfo=UTC)
DAY = "2026-12-20"
KEY = b"s" * 32
STREAM = "stock"


def observation_batch():
    records, previous = [], GENESIS
    for i, subject in enumerate(("AAA", "BBB"), 1):
        payload = {
            "outcome_tag": "FADED",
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
            "source_row_hash": digest(subject),
            "authority": "RESEARCH_ONLY",
        }
        body = {
            "schema": "scorpion.research.exchange.v1",
            "kind": "STOCK_OBSERVATION",
            "source_id": digest({"session": DAY, "subject": subject, "payload": payload}),
            "subject": subject,
            "session": DAY,
            "occurred": DAY + "T00:00:00.000000+00:00",
            "available": utc(T),
            "research_only": True,
            "payload": payload,
            "payload_hash": digest(payload),
        }
        h = digest({"sequence": i, "body": body, "previous": previous})
        records.append({"sequence": i, "previous": previous, "record_hash": h, "body": body})
        previous = h
    m = {
        "schema": "scorpion.research.delta.v2",
        "after_sequence": 0,
        "after_hash": GENESIS,
        "end_sequence": 2,
        "end_hash": previous,
        "source_sequence": 2,
        "source_head": previous,
        "records": records,
        "research_only": True,
        "execution_authority": False,
    }
    return {**m, "batch_hash": digest(m)}


def capture_batch(obs, *, bad_member=False, bad_anchor=False):
    records, previous = [], GENESIS
    for i, (day, pos, ids) in enumerate(
        [
            ("2026-12-19", 0, []),
            (DAY, 1, [obs["records"][0]["body"]["source_id"]]),
            (DAY, 2, sorted(x["body"]["source_id"] for x in obs["records"])),
        ],
        1,
    ):
        if bad_member and i == 2:
            ids = [obs["records"][1]["body"]["source_id"]]
        anchor = [pos, GENESIS if pos == 0 else obs["records"][pos - 1]["record_hash"]]
        if bad_anchor and i == 2:
            anchor[1] = "c" * 64
        identity = {
            "schema": "scorpion.stock.research-census.v1",
            "session": day,
            "observation_ids": ids,
            "source_artifacts": {
                "curriculum": None if i == 1 else "a" * 64,
                "verdict": None,
                "followthrough": None,
            },
            "scope": "SUPPLIED_HISTORICAL_ROWS_ONLY",
        }
        body = {
            **identity,
            "capture_id": digest(identity),
            "captured_at": utc(T),
            "observation_anchor": anchor,
            "research_only": True,
            "execution_authority": False,
        }
        h = digest({"sequence": i, "body": body, "previous": previous})
        records.append({"sequence": i, "previous": previous, "record_hash": h, "body": body})
        previous = h
    m = {
        "schema": "scorpion.stock.capture-delta.v1",
        "after_sequence": 0,
        "after_hash": GENESIS,
        "end_sequence": 3,
        "end_hash": previous,
        "observation_ack": [2, obs["end_hash"]],
        "records": records,
        "research_only": True,
        "execution_authority": False,
    }
    return {**m, "batch_hash": digest(m)}


def init(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    obs = observation_batch()
    raw = tmp_path / "source.json"
    raw.write_text(json.dumps(obs))
    return lake, obs, raw


def test_capture_membership_inside_observation_batch_and_empty_session(tmp_path):
    lake, obs, raw = init(tmp_path)
    import_delta(lake, raw, stream=STREAM, now=T)
    b = capture_batch(obs)
    assert import_capture_delta(lake, b, stream=STREAM, now=T)["inserted"] == 3
    assert capture_cursor(lake, STREAM) == (3, b["end_hash"])
    records = lake.records(kind="STOCK_CAPTURE")
    assert records[0].body["payload"]["observation_ids"] == []
    assert all(r.body["provenance"] == "HISTORICAL" for r in records)
    assert import_capture_delta(lake, b, stream=STREAM, now=T)["status"] == "REPLAY"
    assert len(lake.records(kind="STOCK_CAPTURE")) == 3
    assert cursor(lake, STREAM) == (2, obs["end_hash"])
    lake.verify()


@pytest.mark.parametrize("field", ["bad_member", "bad_anchor"])
def test_wrong_source_membership_or_middle_anchor_rolls_back_whole_batch(tmp_path, field):
    lake, obs, raw = init(tmp_path)
    import_delta(lake, raw, stream=STREAM, now=T)
    head = lake.head()
    with pytest.raises(IntegrityError, match="membership"):
        import_capture_delta(lake, capture_batch(obs, **{field: True}), stream=STREAM, now=T)
    assert lake.head() == head and capture_cursor(lake, STREAM) == (0, GENESIS)


def test_no_capture_ahead_of_observation_chain(tmp_path):
    lake, obs, _ = init(tmp_path)
    with pytest.raises(IntegrityError, match="precedes"):
        import_capture_delta(lake, capture_batch(obs), stream=STREAM, now=T)
    assert lake.head()[0] == 0


def test_authenticated_receipt_ack_after_commit_and_recovery(tmp_path):
    lake, obs, _ = init(tmp_path)
    root = tmp_path / "spool"
    publish(slot(root, STREAM, "DELTA"), signed(STREAM, "DELTA", obs, KEY))
    consume_pending(lake, root, stream=STREAM, key=KEY)
    b = capture_batch(obs)
    publish(slot(root, STREAM, "CAPTURE_DELTA"), signed(STREAM, "CAPTURE_DELTA", b, KEY))
    assert consume_captures(lake, root, stream=STREAM, key=KEY)["inserted"] == 3
    ack = slot(root, STREAM, "CAPTURE_ACK")
    assert read_signed(ack, STREAM, "CAPTURE_ACK", KEY)["head"] == b["end_hash"]
    ack.unlink()
    assert consume_captures(lake, root, stream=STREAM, key=KEY)["inserted"] == 0
    assert read_signed(ack, STREAM, "CAPTURE_ACK", KEY)["sequence"] == 3


def test_legacy_index_restored_only_from_original_authenticated_delta(tmp_path, monkeypatch):
    import scorpion.compound.exchange as exchange

    lake, obs, raw = init(tmp_path)
    original = exchange._index_batch
    monkeypatch.setattr(exchange, "_index_batch", lambda *a: None)
    import_delta(lake, raw, stream=STREAM, now=T)
    monkeypatch.setattr(exchange, "_index_batch", original)
    root = tmp_path / "spool"
    b = capture_batch(obs)
    publish(slot(root, STREAM, "CAPTURE_DELTA"), signed(STREAM, "CAPTURE_DELTA", b, KEY))
    result = consume_captures(lake, root, stream=STREAM, key=KEY)
    assert result["status"] == "WAITING_FOR_ARCHIVED_DELTA"
    assert not slot(root, STREAM, "CAPTURE_ACK").exists()
    publish(slot(root, STREAM, "DELTA"), signed(STREAM, "DELTA", obs, KEY))
    assert consume_captures(lake, root, stream=STREAM, key=KEY)["status"] == "RESTORED_LEGACY_INDEX"
    assert len(lake.records(kind="STOCK_SOURCE_INDEX")) == 1
    assert consume_captures(lake, root, stream=STREAM, key=KEY)["inserted"] == 3
    assert len(lake.records(kind="STOCK_OBSERVATION")) == 2


def test_capture_empty_session_in_private_evidence_room(tmp_path):
    from scorpion.compound.evidence_room import inventory

    lake, obs, raw = init(tmp_path)
    import_delta(lake, raw, stream=STREAM, now=T)
    import_capture_delta(lake, capture_batch(obs), stream=STREAM, now=T)
    rows = inventory(lake)["historical_stock_capture_sessions"]
    assert len(rows) == 2
    assert rows[0]["zero_supplied_outcomes"] is True
    assert rows[0]["artifact_states"] == ["CURRICULUM_ABSENT"]
    assert rows[1]["receipts"] == 2 and rows[1]["zero_supplied_outcomes"] is False


def test_cross_system_review_projection_exact_receipt_covered_prefix(tmp_path):
    from scorpion.compound.evidence_room import inventory

    lake, obs, raw = init(tmp_path)
    import_delta(lake, raw, stream=STREAM, now=T)
    assert inventory(lake)["stock_review_projections"] == []
    batch = capture_batch(obs)
    import_capture_delta(lake, batch, stream=STREAM, now=T)
    report = inventory(lake)["stock_review_projections"][0]
    units = []
    for entry in obs["records"]:
        body = entry["body"]
        p = body["payload"]
        ids = [
            r["body"]["capture_id"]
            for r in batch["records"]
            if body["source_id"] in r["body"]["observation_ids"]
        ]
        units.append(
            {
                "unit_id": digest([DAY, body["subject"]]),
                "session": DAY,
                "cohort": "QUARANTINE",
                "quarantine_reasons": ["UNKNOWN_REPORTED_REGIME", "UNKNOWN_FLOAT"],
                "observation_ids": [body["source_id"]],
                "capture_ids": sorted(ids),
                "semantic_variant_ids": [
                    digest({k: v for k, v in p.items() if k != "source_row_hash"})
                ],
                "reported_context_ids": [
                    digest(
                        {
                            k: p[k]
                            for k in (
                                "lane",
                                "regime",
                                "morning_bucket",
                                "float_known",
                                "regime_unknown",
                            )
                        }
                    )
                ],
            }
        )
    expected = digest(
        {
            "schema": "scorpion.stock.review-projection.v1",
            "observation_anchor": [2, obs["end_hash"]],
            "receipt_anchor": [3, batch["end_hash"]],
            "units": sorted(units, key=lambda u: u["unit_id"]),
        }
    )
    assert report["review_projection_hash"] == expected
    assert report["cohorts"] == {"QUARANTINE": 2}
    assert report["publisher_summary_used"] is False
    assert report["source_artifact_bytes_verified"] is False
    assert report["execution_authority"] is False
