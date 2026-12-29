from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import journal
from test_screenshot_trade_intelligence import T, evidence, key, policy, signed

from scorpion import screenshot_broker_review as broker
from scorpion import screenshot_replay as replay
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.options_paper_probe import AccountEvidence, OptionsPaperProbe, VerifiedContract
from scorpion.provenance import stable_hash

NS = 10**9


def enroll(path: Path, *, external: bool = False) -> tuple[Any, ...]:
    keys = tuple(Ed25519PrivateKey.generate() for _ in range(3))
    p = policy(keys)
    if external:
        p["data_class"] = "DECLARED_EXTERNAL_PAPER"
    _, head = run(path, GENESIS, p, as_of_ns=T)
    sk = Ed25519PrivateKey.generate()
    plan = {"schema": replay.POLICY, "authority": "RESEARCH_ONLY",
            "screenshot_policy_sha256": stable_hash(p), "frozen_ns": T,
            "expires_ns": T+1000*NS, "replay_key": key(sk), "wait_ns": 2*NS,
            "horizon_ns": 4*NS, "sample_ns": NS, "discount_ppm": 100_000,
            "fee_microusd_per_contract": 1_000_000, "min_cohort": 20}
    _, head = run(path, head, plan, as_of_ns=T)
    e = evidence(p, keys)
    if external:
        src = e["source"]["payload"]
        src["data_class"] = p["data_class"]
        e["source"] = signed(keys, "SOURCE", src)
        rec = e["recognition"]["payload"]
        rec["source_sha256"] = stable_hash(src)
        e["recognition"] = signed(keys, "OCR", rec)
        q = e["quote"]["payload"]
        q["source_sha256"] = stable_hash(src)
        q["data_class"] = p["data_class"]
        e["quote"] = signed(keys, "QUOTE", q)
    result, head = run(path, head, e, as_of_ns=e["as_of_ns"])
    return plan, sk, result, head


def outcome(plan: Any, sk: Ed25519PrivateKey, result: Any) -> dict[str, Any]:
    start = result["as_of_ns"]
    samples = [{"quote_id_sha256": stable_hash(("sample", i)), "event_ns": start+i*NS,
                "known_ns": start+i*NS, "bid_microusd": 1_000_000 if i < 4 else 1_300_000,
                "ask_microusd": 1_050_000 if i < 4 else 1_310_000,
                "bid_size": 10, "ask_size": 10} for i in range(1, 5)]
    p = {"policy_sha256": stable_hash(plan), "evidence_sha256": result["report_sha256"],
         "contract_key": result["contract_key"], "samples": samples, "known_ns": start+4*NS}
    return {"schema": replay.OUTCOME, "authority": "RESEARCH_ONLY", "payload": p,
            "signature": sk.sign(replay.signing_bytes(p)).hex(), "as_of_ns": start+4*NS}


def test_matched_replay_persists_and_reports_no_alpha(tmp_path: Path) -> None:
    path = journal(tmp_path)
    plan, sk, result, head = enroll(path)
    e = outcome(plan, sk, result)
    r, head = run(path, head, e, as_of_ns=e["as_of_ns"])
    assert r["immediate_touch_pnl_microusd"] == 16_000_000
    assert r["wait_touch_pnl_microusd"] == 40_000_000
    status, same = run(path, head, {"schema": replay.STATUS, "authority": "RESEARCH_ONLY"},
                       as_of_ns=e["as_of_ns"])
    assert same == head and status["pending_count"] == 0
    assert status["usable_matched_count"] == 1
    assert not status["sample_floor_met"] and not status["authorizes_orders"]
    assert not status["expected_alpha_verified"]
    with pytest.raises(ValueError, match="duplicate"):
        run(path, head, e, as_of_ns=e["as_of_ns"])


@pytest.mark.parametrize("defect", ["future", "missing", "duplicate", "signature", "wrong_contract"])
def test_replay_rejects_contaminated_observations(tmp_path: Path, defect: str) -> None:
    path = journal(tmp_path)
    plan, sk, result, head = enroll(path)
    e = outcome(plan, sk, result)
    p = e["payload"]
    if defect == "future":
        p["samples"][0]["known_ns"] += 1
    elif defect == "missing":
        p["samples"].pop()
    elif defect == "duplicate":
        p["samples"][1]["quote_id_sha256"] = p["samples"][0]["quote_id_sha256"]
    elif defect == "wrong_contract":
        p["contract_key"] = "XYZ|CALL|100|2027-01-15"
    if defect != "signature":
        e["signature"] = sk.sign(replay.signing_bytes(p)).hex()
    else:
        e["signature"] = "0"*128
    with pytest.raises(ValueError):
        run(path, head, e, as_of_ns=e["as_of_ns"])


def test_insufficient_exit_depth_is_not_a_zero_pnl(tmp_path: Path) -> None:
    path = journal(tmp_path)
    plan, sk, result, head = enroll(path)
    e = outcome(plan, sk, result)
    e["payload"]["samples"][-1]["bid_size"] = 0
    e["signature"] = sk.sign(replay.signing_bytes(e["payload"])).hex()
    r, _ = run(path, head, e, as_of_ns=e["as_of_ns"])
    assert r["immediate_touch_pnl_microusd"] is None
    assert r["wait_touch_pnl_microusd"] is None


def probe() -> Any:
    p = Mock(spec=OptionsPaperProbe)
    p.account.return_value = AccountEvidence("paper-test", Decimal("100000"),
                                             Decimal("100000"), "a"*64)
    p.contract.return_value = VerifiedContract("ABC270115C00100000", "ABC",
                                               date(2027, 1, 15), "call", Decimal(100), "b"*64)
    return p


def test_broker_review_binds_native_contract_and_account(tmp_path: Path) -> None:
    path = journal(tmp_path)
    _, _, result, head = enroll(path, external=True)
    p = probe()
    r = broker.prepare_review(path, head, result["report_sha256"], probe=p,
                              pinned_account="paper-test", max_fee_cents_per_contract=100,
                              clock_ns=lambda: T+10)
    assert r["symbol"] == "ABC270115C00100000" and r["quantity"] == 2
    assert r["max_debit_cents"] == 24_200
    assert not r["authorizes_orders"] and not r["portfolio_reservation_verified"]
    p.contract.assert_called_once_with("ABC270115C00100000", date(2026, 12, 29))


@pytest.mark.parametrize("external,wrong_account,expired", [
    (False, False, False), (True, True, False), (True, False, True)])
def test_broker_review_refuses_synthetic_wrong_account_and_expiry(
    tmp_path: Path, external: bool, wrong_account: bool, expired: bool,
) -> None:
    path = journal(tmp_path)
    _, _, result, head = enroll(path, external=external)
    times = iter((T+10, T+5*NS if expired else T+11))
    with pytest.raises(ValueError):
        broker.prepare_review(path, head, result["report_sha256"], probe=probe(),
                              pinned_account="wrong" if wrong_account else "paper-test",
                              max_fee_cents_per_contract=100, clock_ns=lambda: next(times))


@pytest.mark.parametrize("contract", ["ABC|CALL|0|2027-01-15", "ABC|CALL|1e2|2027-01-15",
                                      "ABC|CALL|100.0001|2027-01-15", "ABC|PUT|100|2027-02-30"])
def test_reject_noncanonical_option(contract: str) -> None:
    with pytest.raises(ValueError):
        broker.occ(contract)


def test_replay_quote_quarantine_propagates_to_observatory(tmp_path: Path) -> None:
    from scorpion import institutional_integrity as integrity
    from scorpion.institutional_asset_journal import append

    path = journal(tmp_path)
    plan, sk, result, head = enroll(path)
    admin = Ed25519PrivateKey.generate()
    q = {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
         "reviewer_key": key(admin), "frozen_ns": result["as_of_ns"]}
    head = append(path, head, q)
    e = outcome(plan, sk, result)
    _, head = run(path, head, e, as_of_ns=e["as_of_ns"])
    receipt = {"policy_sha256": stable_hash(q),
               "root_sha256": e["payload"]["samples"][0]["quote_id_sha256"],
               "case_sha256": "c"*64, "reason": "SOURCE_INTEGRITY",
               "reviewed_ns": e["as_of_ns"]+1}
    head = append(path, head, {"schema": integrity.INCIDENT, "authority": "RESEARCH_ONLY",
                              "receipt": receipt,
                              "signature": admin.sign(integrity.signing_bytes(receipt)).hex()})
    status, _ = run(path, head, {"schema": replay.STATUS, "authority": "RESEARCH_ONLY"},
                    as_of_ns=e["as_of_ns"]+1)
    assert status["observed_count"] == 1 and status["usable_matched_count"] == 0
    assert status["unusable_count"] == 1


def test_review_head_race_refuses_artifact(tmp_path: Path) -> None:
    from scorpion import institutional_integrity as integrity
    from scorpion.institutional_asset_journal import append

    path = journal(tmp_path)
    _, _, result, head = enroll(path, external=True)
    p = probe()
    original = p.contract.return_value

    def race(*args: Any) -> Any:
        append(path, head, {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
                            "reviewer_key": key(Ed25519PrivateKey.generate()),
                            "frozen_ns": T+10})
        return original

    p.contract.side_effect = race
    with pytest.raises(ValueError, match="expected head mismatch"):
        broker.prepare_review(path, head, result["report_sha256"], probe=p,
                              pinned_account="paper-test", max_fee_cents_per_contract=100,
                              clock_ns=lambda: T+11)
