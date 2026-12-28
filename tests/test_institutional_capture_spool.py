from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.institutional_capture_spool import (
    POLICY,
    SEGMENT,
    drain,
    initialize,
    signing_bytes,
    verify,
)
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash


def fixture(tmp_path: Path) -> tuple[Any, ...]:
    tmp_path.chmod(0o700)
    spool = tmp_path / "spool"
    spool.mkdir(mode=0o700)
    producer, reviewer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    policy = {"schema": POLICY, "authority": "NORMALIZED_RESEARCH_ONLY",
              "data_class": "SYNTHETIC", "dataset": "SYNTHETIC", "stream": "LOCAL",
              "instrument": "TEST", "producer_key": producer.public_key().public_bytes_raw().hex(),
              "reviewer_key": reviewer.public_key().public_bytes_raw().hex(),
              "entitlement_reference_sha256": "a"*64, "valid_from_ns": 1,
              "valid_until_ns": 10000, "max_lag_ns": 100, "max_records": 16}
    pin = stable_hash(policy)
    path = tmp_path / "capture.db"
    initialize(path, policy, pin)
    return path, spool, producer, reviewer, policy, pin


def segment(producer: Any, reviewer: Any, pin: str, *, seq: int = 1,
            parent: str = GENESIS, source: str = "b"*64) -> dict[str, Any]:
    rows = [{"source_id": source, "kind": "QUOTE", "data": {
        "instrument": "TEST", "event_ns": seq*100, "known_ns": seq*100+1,
        "bid_nano": 100, "ask_nano": 101, "bid_size": 1, "ask_size": 2}}]
    payload = {"schema": SEGMENT, "policy_sha256": pin, "sequence": seq, "parent": parent,
               "created_ns": seq*100+2, "first_record": seq, "records": rows,
               "normalized_sha256": stable_hash(rows)}
    review = {"segment_sha256": stable_hash(payload), "policy_sha256": pin,
              "reviewed_ns": seq*100+3, "decision": "ADMIT_NORMALIZED_RESEARCH"}
    return {"segment": payload, "review": review,
            "producer_signature": producer.sign(signing_bytes("producer", payload)).hex(),
            "reviewer_signature": reviewer.sign(signing_bytes("reviewer", review)).hex()}


def put(spool: Path, seq: int, envelope: dict[str, Any]) -> None:
    file = spool / f"segment-{seq:08d}.json"
    file.write_text(canonical_json(envelope))
    file.chmod(0o600)


def test_admission_and_checkpoint(tmp_path: Path) -> None:
    path, spool, producer, reviewer, policy, pin = fixture(tmp_path)
    put(spool, 1, segment(producer, reviewer, pin))
    report = drain(path, spool, policy, pin, GENESIS, 1000)
    assert report["records"] == 1 and report["authorizes_orders"] is False
    with pytest.raises(ValueError, match="checkpoint"):
        drain(path, spool, policy, pin, GENESIS, 1000)
    assert verify(path, policy, pin, report["head"], 1000) == report
    put(spool, 2, segment(producer, reviewer, pin, seq=2, parent=report["head"], source="c"*64))
    second = drain(path, spool, policy, pin, report["head"], 1000)
    assert second["records"] == 2
    assert verify(path, policy, pin, second["head"], 1000) == second


@pytest.mark.parametrize("fault", ["signature", "duplicate", "future", "parent", "permissions"])
def test_atomic_fail_closed(tmp_path: Path, fault: str) -> None:
    path, spool, producer, reviewer, policy, pin = fixture(tmp_path)
    first = segment(producer, reviewer, pin)
    put(spool, 1, first)
    head = stable_hash(("scorpion.capture-link.v1", GENESIS, first))
    second = segment(producer, reviewer, pin, seq=2,
                     parent=GENESIS if fault == "parent" else head,
                     source="b"*64 if fault == "duplicate" else "c"*64)
    if fault == "signature":
        second["reviewer_signature"] = "0"*128
    put(spool, 2, second)
    if fault == "permissions":
        (spool / "segment-00000002.json").chmod(0o644)
    with pytest.raises(ValueError):
        drain(path, spool, policy, pin, GENESIS, 150 if fault == "future" else 1000)
    assert verify(path, policy, pin, GENESIS, 1000)["records"] == 0


def test_reviewer_key_separation(tmp_path: Path) -> None:
    _, _, _, _, policy, _ = fixture(tmp_path)
    policy["reviewer_key"] = policy["producer_key"]
    with pytest.raises(ValueError, match="distinct"):
        initialize(tmp_path / "other.db", policy, stable_hash(policy))
