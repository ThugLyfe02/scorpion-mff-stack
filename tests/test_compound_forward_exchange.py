"""Independent receiver admission, rollback, replay and evidence-room accounting."""

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from scorpion.compound import forward_contract as c
from scorpion.compound.evidence_room import inventory
from scorpion.compound.forward_exchange import consume_forward, import_forward
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.wire import publish, read_signed, signed, slot

KEY = b"k" * 32
STREAM = "stock-prod"
NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)


def certificate(snapshots=1, labels=0, *, scope="a" * 64):
    value = {
        "schema": c.CERT,
        "journal_name": "forward-predictions-bbbbbbbbbbbbbbbb.sqlite",
        "certificate_recipe_hash": "a" * 64,
        "prediction_recipe_hash": "b" * 64,
        "decision_quality_implementation_hash": "c" * 64,
        "prediction_report_hash": "d" * 64,
        "decision_quality_hash": "e" * 64,
        "journal_anchor": [snapshots + labels, c.digest([snapshots, labels])],
        "evaluation_cutoff": "2026-10-01T12:00:00+00:00",
        "snapshot_count": snapshots,
        "forecast_count": snapshots * 2,
        "label_count": labels,
        "scopes": [
            {
                "scope_hash": scope,
                "snapshots": snapshots,
                "candidate_symbols": snapshots * 3,
                "forecast_count": snapshots * 2,
                "closed": labels,
                "scored": labels,
                "unknown_closed": 0,
                "pending": snapshots * 2 - labels,
            }
        ],
        "timestamp_scope": "LOCAL_CHAIN_NOT_EXTERNAL_TIMESTAMP",
        "actual_fill_claim": False,
        "return_claim": False,
        **c.AUTHORITY,
    }
    return {**value, "replay_certificate_hash": c.digest(value)}


def make_batch(previous, cert):
    quality = [
        {
            "scope_hash": scope["scope_hash"],
            "calibrated_scored": 0,
            "issued_scored": 0,
            "brier": 0.2 if scope["scored"] else None,
            "prior_brier": 0.25 if scope["scored"] else None,
            "calibrated_brier": None,
            "calibrated_prior_brier": None,
            "issued_direction_accuracy": None,
            "prior_improvement_lower": 0.05 if scope["closed"] else None,
            "prior_improvement_upper": 0.05 if scope["closed"] else None,
            "neutral_improvement_lower": 0.05 if scope["closed"] else None,
            "neutral_improvement_upper": 0.05 if scope["closed"] else None,
        }
        for scope in cert["scopes"]
    ]
    return c.make_batch(previous, cert, quality)


def export(root, value):
    publish(
        slot(root, STREAM, "FORWARD_DELTA", value["previous"]["sequence"]),
        signed(STREAM, "FORWARD_DELTA", value, KEY),
    )


def test_receiver_crash_ack_repair_and_scope_growth(tmp_path):
    lake, spool = Lake(tmp_path / "ledger"), tmp_path / "spool"
    one = certificate()
    first = make_batch(c.GENESIS_ACK, one)
    export(spool, first)
    # Simulate commit before the transport ACK.
    assert import_forward(lake, first, stream=STREAM, now=NOW)["status"] == "FORWARD_ADMITTED"
    original = lake.head()
    assert consume_forward(lake, spool, stream=STREAM, key=KEY)["acknowledged"] == c.endpoint(one)
    assert lake.head() == original
    ack = slot(spool, STREAM, "FORWARD_ACK")
    assert read_signed(ack, STREAM, "FORWARD_ACK", KEY) == c.endpoint(one)
    two = certificate(2, 1)
    second = make_batch(c.endpoint(one), two)
    export(spool, second)
    assert consume_forward(lake, spool, stream=STREAM, key=KEY)["status"] == "FORWARD_ADMITTED"
    assert import_forward(lake, first, stream=STREAM, now=NOW)["status"] == "FORWARD_REPLAY"
    assert lake.verify()[0] == 2
    data = inventory(lake)["forward_knowledge_imports"]
    assert data["streams"][0]["accepted_checkpoints"] == 2
    assert data["streams"][0]["additional_journal_events_since_first"] == 2
    assert data["streams"][0]["forecast_count"] == 4
    assert data["streams"][0]["quality_projection"][0]["brier"] == 0.2
    assert (
        data["streams"][0]["quality_projection"][0]["research_review_status"]
        == "INSUFFICIENT_EVIDENCE"
    )
    assert data["cross_stream_counts_pooled"] is False
    assert data["independent_market_validation"] is False
    assert data["execution_authority"] is False
    # A stale real ACK is reparable, a fabricated ACK is not.
    publish(ack, signed(STREAM, "FORWARD_ACK", c.endpoint(one), KEY), replace=True)
    assert consume_forward(lake, spool, stream=STREAM, key=KEY)["acknowledged"] == c.endpoint(two)
    fake = {**c.endpoint(two), "certificate_hash": "f" * 64}
    publish(ack, signed(STREAM, "FORWARD_ACK", fake, KEY), replace=True)
    with pytest.raises(IntegrityError, match="not in accepted"):
        consume_forward(lake, spool, stream=STREAM, key=KEY)


def test_provenance_tamper_and_scope_regression(tmp_path):
    lake = Lake(tmp_path / "ledger")
    one = certificate()
    original = make_batch(c.GENESIS_ACK, one)
    import_forward(lake, original, stream=STREAM, now=NOW)
    head = lake.head()
    bad = certificate(2, 1, scope="9" * 64)
    with pytest.raises(ValueError, match="scope missing"):
        import_forward(lake, make_batch(c.endpoint(one), bad), stream=STREAM, now=NOW)
    with pytest.raises(IntegrityError, match="durable cursor"):
        import_forward(lake, make_batch(c.GENESIS_ACK, certificate(2, 1)), stream=STREAM, now=NOW)
    malformed = deepcopy(certificate(2, 1))
    malformed["scopes"][0]["scored"] = 2
    malformed["replay_certificate_hash"] = c.digest(
        {k: v for k, v in malformed.items() if k != "replay_certificate_hash"}
    )
    with pytest.raises(ValueError, match="accounting"):
        make_batch(c.endpoint(one), malformed)
    for field in ("execution_authority", "promotion_authority", "actual_fill_claim", "return_claim"):
        forged = {**one, field: True}
        forged["replay_certificate_hash"] = c.digest(
            {k: v for k, v in forged.items() if k != "replay_certificate_hash"}
        )
        with pytest.raises(ValueError):
            c.certificate(forged)
    assert lake.head() == head


def test_wrong_key_no_admission_and_future_cutoff(tmp_path):
    lake = Lake(tmp_path / "ledger")
    value = make_batch(c.GENESIS_ACK, certificate())
    export(tmp_path / "spool", value)
    with pytest.raises(ValueError, match="authentication"):
        consume_forward(lake, tmp_path / "spool", stream=STREAM, key=b"z" * 32)
    with pytest.raises(IntegrityError, match="receiver time"):
        import_forward(lake, value, stream=STREAM, now=datetime(2025, 1, 1, tzinfo=UTC))
    assert lake.head()[0] == 0
