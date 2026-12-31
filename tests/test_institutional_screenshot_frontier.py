from __future__ import annotations

from pathlib import Path

import pytest
import test_institutional_compounding_frontier as fixtures
import test_institutional_execution_transfer as transfer_fixture
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import journal

from scorpion import institutional_broker_authority as broker
from scorpion import institutional_integrity as integrity
from scorpion import institutional_learning_inbox as inbox
from scorpion import institutional_margin_calibration as margin
from scorpion import institutional_revocation_delivery as revocation
from scorpion.institutional_asset_journal import append
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def test_prospective_margin_calibration(tmp_path: Path) -> None:
    f = fixtures.TestSolvency()
    f.setUp()
    reviewer = Ed25519PrivateKey.generate()
    base = f.manifest()
    challenge = {"account_pin": base["policy"]["account_pin"], "data_class": "SYNTHETIC",
                 "solvency_policy_sha256": base["policy_sha256"], "nonce_sha256": "d"*64,
                 "reviewer_key": fixtures.key(reviewer), "frozen_ns": 2, "expires_ns": 12,
                 "journal_head": GENESIS}
    receipt = {"challenge_sha256": stable_hash(challenge),
               "broker_snapshot_sha256": stable_hash(base["broker_snapshot"]),
               "ledger_snapshot_sha256": stable_hash(base["ledger_snapshot"]),
               "reviewed_ns": 10, "endpoint_class": "SYNTHETIC", "decision": "REVIEWED_DECLARATION"}
    evidence = {"schema": broker.INPUT, "authority": "RESEARCH_ONLY", "challenge": challenge,
                "challenge_pin": stable_hash(challenge), "solvency": base, "receipt": receipt,
                "signature": reviewer.sign(broker.signing_bytes(receipt)).hex()}
    path = journal(tmp_path)
    head = append(path, GENESIS, {"schema": broker.CHALLENGE, "authority": "RESEARCH_ONLY",
                                  "challenge": challenge})
    predicted = [{k: r[k] for k in ("instrument", "quantity", "multiplier",
                                   "maintenance_per_unit_microusd")} for r in f.positions]
    predicted[0]["maintenance_per_unit_microusd"] = 1
    plan = {"schema": margin.PLAN, "authority": "RESEARCH_ONLY",
            "challenge_sha256": stable_hash(challenge), "model_revision_sha256": "b"*64,
            "frozen_ns": 3, "predicted_maintenance": predicted, "maximum_underestimate_microusd": 0}
    head = append(path, head, plan)
    result, _ = run(path, head, {"schema": margin.REPORT, "authority": "RESEARCH_ONLY"}, as_of_ns=3)
    assert result["rows"][0]["flags"] == ["UNRESOLVED_CHALLENGE"]
    _, head = run(path, head, {"schema": broker.FINALIZE, "authority": "RESEARCH_ONLY",
                              "manifest": evidence}, as_of_ns=10)
    result, _ = run(path, head, {"schema": margin.REPORT, "authority": "RESEARCH_ONLY"}, as_of_ns=10)
    assert result["rows"][0]["flags"] == ["UNDER_ESTIMATION_LIMIT_MISSED"]
    assert result["rows"][0]["cells"][0]["underestimate_microusd"] == 90
    assert not result["actual_broker_margin_verified"]
    with pytest.raises(ValueError):
        append(path, head, plan)


def test_local_revocation_dispatch_and_readback(tmp_path: Path) -> None:
    f = transfer_fixture.TestTransfer()
    f.setUp()
    try:
        f.register()
        signer = Ed25519PrivateKey.generate()
        review = f.passport_policy(signer)
        _, f.head = run(f.db, f.head, review, as_of_ns=f.plan["frozen_ns"])
        admin = Ed25519PrivateKey.generate()
        policy = {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
                  "reviewer_key": fixtures.key(admin), "frozen_ns": f.plan["frozen_ns"]}
        f.head = append(f.db, f.head, policy)
        f.finish_target()
        f.finalize()
        clock = f.plan["deadline_ns"]+1
        case = {"policy_sha256": stable_hash(policy), "root_sha256": f.plan["source_policy_sha256"],
                "case_sha256": "a"*64, "reason": "SOURCE_INTEGRITY", "reviewed_ns": clock}
        f.head = append(f.db, f.head, {"schema": integrity.INCIDENT, "authority": "RESEARCH_ONLY",
                                       "receipt": case,
                                       "signature": admin.sign(integrity.signing_bytes(case)).hex()})
        receiver_key = Ed25519PrivateKey.generate()
        receiver = {"schema": inbox.POLICY, "authority": "RESEARCH_ONLY", "receiver": "c"*32,
                    "revocation_key": fixtures.key(receiver_key),
                    "valid_from_ns": f.plan["frozen_ns"],
                    "valid_until_ns": clock+100,
                    "trusted_plans": [{"plan_sha256": stable_hash(f.plan), "data_class": "SYNTHETIC",
                                       "passport_policy_sha256": stable_hash(review),
                                       "reviewer_key": fixtures.key(signer)}]}
        target = tmp_path/"inbox.db"
        tmp_path.chmod(0o700)
        pin = stable_hash(receiver)
        inbox.initialize(target, receiver, pin)
        preview, same = run(f.db, f.head, {"schema": revocation.PREVIEW, "authority": "RESEARCH_ONLY",
                                         "receiver_policy": receiver, "receiver_pin": pin},
                            as_of_ns=clock)
        assert same == f.head
        receipt = preview["rows"][0]["receipt"]
        row = {"schema": inbox.REVOKE, "authority": "RESEARCH_ONLY", "receipt": receipt,
               "signature": receiver_key.sign(inbox.signing_bytes(receipt)).hex()}
        manifest = {"schema": revocation.DELIVER, "authority": "RESEARCH_ONLY",
                    "receiver_policy": receiver, "receiver_pin": pin, "receiver_journal": str(target),
                    "receiver_head": GENESIS, "revocation": row}
        report, _ = run(f.db, f.head, manifest, as_of_ns=clock)
        assert report["status"] == "APPLIED_VERIFIED"
        assert report["local_receiver_readback_verified"]
        with pytest.raises(ValueError, match="head"):
            run(f.db, f.head, manifest, as_of_ns=clock)
        manifest["receiver_head"] = report["receiver_head"]
        report, _ = run(f.db, f.head, manifest, as_of_ns=clock+1)
        assert report["status"] == "ALREADY_APPLIED_VERIFIED"
    finally:
        f.doCleanups()
