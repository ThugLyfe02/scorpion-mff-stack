"""Authenticated aggregate yield transport: no synthetic fixture is market evidence."""

from copy import deepcopy

import pytest
from test_compound_forward_exchange import KEY, NOW, STREAM, certificate, make_batch

from scorpion.compound import forward_contract as c
from scorpion.compound import yield_exchange as y
from scorpion.compound.evidence_room import inventory
from scorpion.compound.forward_exchange import import_forward
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.wire import publish, signed, slot


def batch(cert, *, recipe="a" * 64):
    s = cert["scopes"][0]
    account = {k: 0 for k in y.SCOPE_FIELDS}
    account.update(
        scope_hash=s["scope_hash"],
        snapshots=s["snapshots"],
        pending_sessions=s["snapshots"],
        candidates=s["candidate_symbols"],
        pending_candidates=s["candidate_symbols"],
    )
    artifact = {
        "schema": "scorpion.stock.evidence-yield.v1",
        "trajectory_hash": "e" * 64,
        "replay_certificate_hash": cert["replay_certificate_hash"],
        "journal_anchor": cert["journal_anchor"],
        "evaluation_cutoff": cert["evaluation_cutoff"],
        "unique_journal_events": cert["journal_anchor"][0],
        "unique_snapshot_events": cert["snapshot_count"],
        "unique_label_events": cert["label_count"],
        "scope_accounts": [account],
        **y.ARTIFACT_FLAGS,
    }
    artifact["evidence_yield_hash"] = c.digest(artifact)
    body = {
        "schema": y.SCHEMA,
        "endpoint": c.endpoint(cert),
        "reporting_recipe_hash": recipe,
        "artifact": artifact,
        **c.AUTHORITY,
    }
    return {**body, "batch_hash": c.digest(body)}


def rehash(value):
    a = value["artifact"]
    a["evidence_yield_hash"] = c.digest({k: v for k, v in a.items() if k != "evidence_yield_hash"})
    value["batch_hash"] = c.digest({k: v for k, v in value.items() if k != "batch_hash"})
    return value


def test_detached_yield_requires_forward_admission_and_no_duplicates(tmp_path):
    lake = Lake(tmp_path / "lake")
    one = certificate()
    value = batch(one)
    with pytest.raises(IntegrityError, match="previously admitted"):
        y.admit(lake, value, stream=STREAM, now=NOW)
    import_forward(lake, make_batch(c.GENESIS_ACK, one), stream=STREAM, now=NOW)
    assert y.admit(lake, value, stream=STREAM, now=NOW)["status"] == "YIELD_ADMITTED"
    head = lake.head()
    assert y.admit(lake, value, stream=STREAM, now=NOW)["status"] == "YIELD_REPLAY"
    assert lake.head() == head
    changed = deepcopy(value)
    changed["artifact"]["trajectory_hash"] = "f" * 64
    with pytest.raises(IntegrityError, match="immutable"):
        y.admit(lake, rehash(changed), stream=STREAM, now=NOW)
    assert (
        inventory(lake)["cross_system_evidence_yield"]["streams"][0]["accepted_yield_checkpoints"]
        == 1
    )


def test_wire_transfer_conservation_progression_and_recipe_boundaries(tmp_path):
    lake, root = Lake(tmp_path / "lake"), tmp_path / "spool"
    first, second = certificate(), certificate(2, 1)
    import_forward(lake, make_batch(c.GENESIS_ACK, first), stream=STREAM, now=NOW)
    import_forward(lake, make_batch(c.endpoint(first), second), stream=STREAM, now=NOW)
    a, b = batch(first), batch(second, recipe="b" * 64)
    for value in (a, b):
        path = slot(root, y.channel(STREAM), "FORWARD_DELTA", value["endpoint"]["sequence"])
        publish(path, signed(y.channel(STREAM), "FORWARD_DELTA", value, KEY))
    assert y.consume(lake, root, stream=STREAM, key=KEY)["admitted"] == 2
    assert y.consume(lake, root, stream=STREAM, key=KEY)["admitted"] == 0
    result = inventory(lake)["cross_system_evidence_yield"]["streams"][0]
    assert result["new_snapshots_since_first"] == 1 and result["new_labels_since_first"] == 1
    assert y.progression(a, b)["reporting_recipe_continuous"] is False
    bad = deepcopy(b)
    bad["artifact"]["scope_accounts"][0]["matched_labels"] = 3
    bad["artifact"]["scope_accounts"][0]["pending_candidates"] -= 3
    with pytest.raises(IntegrityError, match="certified support"):
        y.validate(rehash(bad), second)
    bad = deepcopy(b)
    bad["artifact"]["execution_authority"] = True
    with pytest.raises(IntegrityError, match="authority"):
        y.validate(rehash(bad), second)
