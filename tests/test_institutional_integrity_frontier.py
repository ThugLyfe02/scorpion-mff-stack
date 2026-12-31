from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import test_institutional_compounding_frontier as fixtures
import test_institutional_execution_transfer as transfer_fixture
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import T, journal, learning
from test_institutional_research_portfolio import reservation, setup

from scorpion import institutional_broker_authority as broker
from scorpion import institutional_economic_observatory as economics
from scorpion import institutional_integrity as integrity
from scorpion import institutional_replay_observatory as replay
from scorpion import institutional_risk_scenarios as scenarios
from scorpion import institutional_transfer_passport as passport
from scorpion.institutional_asset_journal import append
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def test_quarantine_propagates_to_existing_passport() -> None:
    f = transfer_fixture.TestTransfer()
    f.setUp()
    try:
        f.register()
        signer = Ed25519PrivateKey.generate()
        policy = f.passport_policy(signer)
        _, f.head = run(f.db, f.head, policy, as_of_ns=f.plan["frozen_ns"])
        admin = Ed25519PrivateKey.generate()
        q = {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
             "reviewer_key": fixtures.key(admin), "frozen_ns": f.plan["frozen_ns"]}
        f.head = append(f.db, f.head, q)
        f.finish_target()
        f.finalize()
        clock = f.plan["deadline_ns"]
        manifest = {"schema": passport.PREVIEW, "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(policy), "decision": passport.APPROVE}
        receipt, _ = run(f.db, f.head, manifest, as_of_ns=clock)
        manifest.update(schema=passport.FINALIZE,
                        signature=signer.sign(passport.signing_bytes(receipt)).hex())
        entry, f.head = run(f.db, f.head, manifest, as_of_ns=clock)
        # Select the exact precommitted source capital policy root.
        root = f.plan["source_policy_sha256"]
        incident = {"policy_sha256": stable_hash(q), "root_sha256": root,
                    "case_sha256": "a"*64, "reason": "SOURCE_INTEGRITY", "reviewed_ns": clock+1}
        envelope = {"schema": integrity.INCIDENT, "authority": "RESEARCH_ONLY",
                    "receipt": incident,
                    "signature": admin.sign(integrity.signing_bytes(incident)).hex()}
        altered = deepcopy(envelope)
        altered["receipt"]["reason"] = "LOOKAHEAD"
        with pytest.raises(ValueError, match="signature"):
            append(f.db, f.head, altered)
        f.head = append(f.db, f.head, envelope)
        report, _ = run(f.db, f.head, {"schema": "scorpion.dependency-cartography-input.v1",
                                      "authority": "RESEARCH_ONLY"}, as_of_ns=clock+1)
        assert stable_hash(entry) in report["quarantined_sha256"]
        assert stable_hash(f.target_policy) not in report["quarantined_sha256"]
        with pytest.raises(ValueError, match="passport"):
            run(f.db, f.head, {"schema": passport.EXPORT, "authority": "RESEARCH_ONLY",
                              "policy_sha256": stable_hash(policy)}, as_of_ns=clock+1)
        with pytest.raises(ValueError, match="duplicate"):
            append(f.db, f.head, envelope)
    finally:
        f.doCleanups()


def test_replay_observatory_does_not_drop_missing_or_pending() -> None:
    req = {"QUOTE": {"minimum_distinct_times": 1, "maximum_silence_ns": 10,
                     "maximum_availability_delay_ns": 5}}
    windows = [{"identity": k*32, "policy_sha256": "a"*64, "start_ns": a,
                "end_ns": a+10, "deadline_ns": a+15, "requirements": req}
               for k, a in (("a", 10), ("b", 30))]
    plan = {"schema": "scorpion.capture-continuity-plan.v1", "authority": "RESEARCH_ONLY",
            "frozen_ns": 1, "data_class": "SYNTHETIC", "windows": windows}
    result = replay.observe(plan, {}, plan_pin=stable_hash(plan), as_of_ns=25)
    assert result["counts"] == {"PENDING": 1, "MISSING_SOURCE": 1, "PASS": 0, "MISSED_COVERAGE": 0}
    assert result["status"] == "REVIEW_REQUIRED"
    with pytest.raises(ValueError, match="pin"):
        replay.observe(plan, {}, plan_pin="f"*64, as_of_ns=25)
    windows[1]["start_ns"] = 15
    with pytest.raises(ValueError, match="overlapping"):
        replay.observe(plan, {}, plan_pin=stable_hash(plan), as_of_ns=25)


def test_broker_review_distinct_signature_and_expiry(tmp_path: Path) -> None:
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
    manifest = {"schema": broker.INPUT, "authority": "RESEARCH_ONLY", "challenge": challenge,
                "challenge_pin": stable_hash(challenge), "solvency": base, "receipt": receipt,
                "signature": reviewer.sign(broker.signing_bytes(receipt)).hex()}
    result = broker.evaluate(manifest, head=GENESIS, as_of_ns=10)
    assert result["three_roles_verified"] and not result["broker_authenticity_verified"]
    path = journal(tmp_path)
    register = {"schema": broker.CHALLENGE, "authority": "RESEARCH_ONLY", "challenge": challenge}
    _, head = run(path, GENESIS, register, as_of_ns=2)
    final = {"schema": broker.FINALIZE, "authority": "RESEARCH_ONLY", "manifest": manifest}
    recorded, head = run(path, head, final, as_of_ns=10)
    assert recorded["challenge_single_use_verified"]
    with pytest.raises(ValueError, match="consumed"):
        run(path, head, final, as_of_ns=10)
    with pytest.raises(ValueError, match="head"):
        run(path, head, register, as_of_ns=2)

    with pytest.raises(ValueError):
        broker.evaluate(manifest, head=GENESIS, as_of_ns=12)
    with pytest.raises(ValueError, match="binding"):
        broker.evaluate(manifest, head="f"*64, as_of_ns=10)
    altered = deepcopy(manifest)
    altered["signature"] = f.broker.sign(broker.signing_bytes(receipt)).hex()
    with pytest.raises(ValueError, match="signature"):
        broker.evaluate(altered, head=GENESIS, as_of_ns=10)


def risk_manifest() -> dict[str, Any]:
    plan = {"frozen_ns": 1, "underlyings": {"EQ": 100_000_000},
            "positions": [{"instrument": "OPT", "underlying": "EQ", "asset_class": "OPTION",
                           "quantity": -2, "multiplier": 100, "mark_microusd": 5_000_000,
                           "maintenance_per_unit_microusd": 500_000_000,
                           "option": {"right": "CALL", "strike_microusd": 100_000_000,
                                      "iv_ppm": 300_000, "rate_ppm": 0,
                                      "expiry_ns": scenarios.YEAR_NS//4}}],
            "paths": [{"scenario": k*32, "steps": [
                {"elapsed_ns": 100, "spot_shocks_ppm": {"EQ": shock},
                 "vol_shocks_ppm": {"EQ": 100_000},
                 "margin_multiple_ppm": 2_000_000, "liquidity_ppm": 500_000,
                 "liquidation_cost_ppm": 1_000, "residual_cost_ppm": 10_000,
                 "cumulative_financing_microusd": 0}]}
                      for k, shock in (("a", 200_000), ("b", -200_000))]}
    return {"schema": scenarios.INPUT, "authority": "RESEARCH_ONLY",
            "plan": plan, "plan_pin": stable_hash(plan)}


def test_derivative_scenarios_joint_stress_and_margin() -> None:
    m = risk_manifest()
    r = scenarios.generate(m, as_of_ns=1)
    marks = [p["steps"][0]["marks"][0] for p in r["scenarios"]]
    assert marks[0]["mark_microusd"] > 5_000_000 > marks[1]["mark_microusd"]
    assert marks[0]["maintenance_per_unit_microusd"] == 1_000_000_000
    assert marks[0]["liquidatable_quantity"] == 1
    assert r["scenario_sha256"] == stable_hash(r["scenarios"])
    assert not r["broker_margin_verified"]
    m["plan"]["paths"][0]["steps"][0]["spot_shocks_ppm"] = {}
    m["plan_pin"] = stable_hash(m["plan"])
    with pytest.raises(ValueError, match="complete joint"):
        scenarios.generate(m, as_of_ns=1)


def test_research_opportunity_abstains_on_unresolved_cost(tmp_path: Path) -> None:
    path, _, policy, head = setup(tmp_path)
    plan, _, _ = learning()
    head = append(path, head, reservation(policy, plan))
    r, same = run(path, head, {"schema": economics.OPPORTUNITY, "authority": "RESEARCH_ONLY"},
                  as_of_ns=T)
    assert same == head
    assert r["comparisons"][0]["status"] == "ABSTAIN"
    assert not r["authorizes_spending"]
