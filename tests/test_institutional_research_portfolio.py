from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import T, journal, learning

from scorpion import institutional_learning_rules as lr
from scorpion import institutional_research_portfolio as rp
from scorpion.institutional_asset_journal import append, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def setup(tmp: Path, budget: int = 1000) -> tuple[Any, ...]:
    path = journal(tmp)
    meter = Ed25519PrivateKey.generate()
    policy = {"schema": rp.POLICY, "authority": "RESEARCH_ONLY", "frozen_ns": T,
              "expires_ns": T+1000000, "budget_microusd": budget,
              "meter_key": meter.public_key().public_bytes_raw().hex(), "data_class": "SYNTHETIC"}
    _, head = run(path, GENESIS, policy, as_of_ns=T)
    return path, meter, policy, head


def reservation(policy: dict[str, Any], plan: dict[str, Any], cost: int = 100,
                source: str | None = None) -> dict[str, Any]:
    return {"schema": rp.RESERVE, "authority": "RESEARCH_ONLY",
            "policy_sha256": stable_hash(policy), "maximum_cost_microusd": cost,
            "learning_plan": plan, "source_claim_sha256": source}


def settlement(policy: dict[str, Any], plan: dict[str, Any], result: dict[str, Any],
               meter: Any, cost: int = 50, meter_id: str | None = None) -> dict[str, Any]:
    receipt = {"policy_sha256": stable_hash(policy), "learning_plan_sha256": stable_hash(plan),
               "learning_result_sha256": result["report_sha256"],
               "meter_id_sha256": meter_id or stable_hash(("meter", plan)),
               "cost_microusd": cost, "cpu_ns": 10000,
               "started_ns": plan["benchmark_plan"]["declared_freeze_ns"],
               "finished_ns": result["as_of_ns"], "metered_ns": result["as_of_ns"]+1}
    return {"schema": rp.SETTLE, "authority": "RESEARCH_ONLY", "receipt": receipt,
            "signature": meter.sign(rp.signing_bytes(receipt)).hex()}


def report(path: Path, head: str, clock: int) -> dict[str, Any]:
    data, same = run(path, head, {"schema": "scorpion.research-portfolio-report-input.v1",
                                  "authority": "RESEARCH_ONLY"}, as_of_ns=clock)
    assert same == head
    return data


def test_atomic_reservation_settlement_and_overrun(tmp_path: Path) -> None:
    path, meter, policy, head = setup(tmp_path, 120)
    plan, evidence, end = learning()
    row = reservation(policy, plan)
    head = append(path, head, row)
    assert report(path, head, T)["held_cost_microusd"] == 100
    assert verify(path, head)["registered_campaigns"] == 1
    plan2, _, _ = learning(1, freeze=T+10)
    plan2["context_sha256"] = "d"*64
    with pytest.raises(ValueError, match="budget exhausted"):
        append(path, head, reservation(policy, plan2))
    with pytest.raises(ValueError, match="expected head"):
        append(path, GENESIS, row)
    result = lr.resolve(plan, evidence, end)
    charge = settlement(policy, plan, result, meter, 150)
    with pytest.raises(ValueError, match="resolved evidence"):
        append(path, head, charge)
    head = append(path, head, result)
    assert report(path, head, end)["held_cost_microusd"] == 100
    forged = deepcopy(charge)
    forged["receipt"]["cost_microusd"] = 0
    with pytest.raises(ValueError, match="signature"):
        append(path, head, forged)
    head = append(path, head, charge)
    output = report(path, head, end+1)
    assert output["held_cost_microusd"] == 0
    assert output["settled_cost_microusd"] == 150
    assert output["overcommitted_microusd"] == 30
    assert not output["new_reservations_possible"]
    assert output["claims"][0]["dispositions"] == {"GAIN_THRESHOLD_MISSED": 1}
    assert not output["authorizes_spending"]
    with pytest.raises(ValueError, match="settlement scope"):
        append(path, head, charge)


def test_transfer_all_cohorts_and_adverse_drift(tmp_path: Path) -> None:
    path, meter, policy, head = setup(tmp_path)
    plan, evidence, clock = learning(probability=900000)
    head = append(path, head, plan)
    head = append(path, head, lr.resolve(plan, evidence, clock))
    source, _ = lr.validate_learning_plan(plan)
    for index in range(1, 5):
        target, evidence, end = learning(index, probability=900000 if index < 4 else 100000,
                                         freeze=clock+100)
        target["context_sha256"] = "d"*64
        head = append(path, head, reservation(policy, target, source=source))
        assert report(path, head, clock+100)["replication_edges"][0]["status"] == (
            "ABSTAIN_OR_THRESHOLD_MISSED")
        result = lr.resolve(target, evidence, end)
        head = append(path, head, result)
        head = append(path, head, settlement(policy, target, result, meter))
        clock = end+1
        output = report(path, head, clock)
        edge = output["replication_edges"][0]
        assert edge["cohorts"] == index
        assert output["settled_cost_microusd"] == index*50
        if index == 3:
            assert edge["status"] == "REPLICATION_THRESHOLD_MET_REVIEW_ONLY"
            assert output["claims"][0]["equal_cohort_gain"] == {"numerator": 6, "denominator": 25}
        if index == 4:
            assert edge["status"] == "ABSTAIN_OR_THRESHOLD_MISSED"
            assert edge["dispositions"]["GAIN_THRESHOLD_MISSED"] == 1
            assert output["claims"][0]["equal_cohort_gain"] == {"numerator": 1, "denominator": 25}


@pytest.mark.parametrize("fault", ["unresolved", "negative", "wrong_recipe", "reuse_group", "same"])
def test_transfer_denial(tmp_path: Path, fault: str) -> None:
    path, _, policy, head = setup(tmp_path)
    plan, evidence, end = learning(probability=100000 if fault == "negative" else 900000)
    head = append(path, head, plan)
    if fault != "unresolved":
        head = append(path, head, lr.resolve(plan, evidence, end))
    target, _, _ = learning(1, freeze=end+100)
    if fault != "same":
        target["context_sha256"] = "d"*64
    if fault == "wrong_recipe":
        target["benchmark_plan"]["cases"][0]["feature_recipe_sha256"] = "e"*64
    if fault == "reuse_group":
        target["benchmark_plan"]["cases"][0]["leakage_group"] = (
            plan["benchmark_plan"]["cases"][0]["leakage_group"])
    source, _ = lr.validate_learning_plan(plan)
    with pytest.raises(ValueError, match="replication"):
        append(path, head, reservation(policy, target, source=source))
    assert verify(path, head)["registered_campaigns"] == 1


def test_inconclusive_cost_and_unbudgeted_mask(tmp_path: Path) -> None:
    path, meter, policy, head = setup(tmp_path)
    clock = T
    for index in range(3):
        plan, evidence, end = learning(index, probability=900000, freeze=clock)
        head = append(path, head, reservation(policy, plan))
        if index == 1:
            evidence["outcomes"].pop()
        result = lr.resolve(plan, evidence, end)
        head = append(path, head, result)
        head = append(path, head, settlement(policy, plan, result, meter))
        clock = end+101
    output = report(path, head, clock)
    assert output["settled_cost_microusd"] == 150
    assert output["claims"][0]["mean_gain_per_declared_usd"] is None
    assert output["claims"][0]["dispositions"]["INCONCLUSIVE"] == 1


def test_meter_id_reuse_and_expiry(tmp_path: Path) -> None:
    path, meter, policy, head = setup(tmp_path)
    clock = T
    for index in range(2):
        plan, evidence, end = learning(index, probability=900000, freeze=clock)
        head = append(path, head, reservation(policy, plan))
        result = lr.resolve(plan, evidence, end)
        head = append(path, head, result)
        charge = settlement(policy, plan, result, meter, meter_id="a"*64)
        if index == 0:
            head = append(path, head, charge)
        else:
            with pytest.raises(ValueError, match="receipt reuse"):
                append(path, head, charge)
        clock = end+101
    output = report(path, head, policy["expires_ns"])
    assert output["held_cost_microusd"] == 100
    assert not output["new_reservations_possible"]


def test_unbudgeted_cohort_blocks_selected_performance(tmp_path: Path) -> None:
    path, meter, policy, head = setup(tmp_path)
    clock = T
    for index in range(4):
        plan, evidence, end = learning(index, probability=900000, freeze=clock)
        if index == 3:
            head = append(path, head, plan)
        else:
            head = append(path, head, reservation(policy, plan))
            result = lr.resolve(plan, evidence, end)
            head = append(path, head, result)
            head = append(path, head, settlement(policy, plan, result, meter))
        clock = end+101
    output = report(path, head, clock)
    assert output["unbudgeted_learning_cohorts"] == 1
    assert output["claims"][0]["unbudgeted_cohorts"] == 1
    assert output["claims"][0]["equal_cohort_gain"] is None


def test_policy_and_manifest_clocks(tmp_path: Path) -> None:
    path, _, policy, head = setup(tmp_path)
    with pytest.raises(ValueError, match="already frozen"):
        append(path, head, policy)
    plan, _, _ = learning()
    row = reservation(policy, plan)
    with pytest.raises(ValueError, match="clock mismatch"):
        run(path, head, row, as_of_ns=T+1)
    row["policy_sha256"] = "0"*64
    with pytest.raises(ValueError, match="scope"):
        append(path, head, row)
    row = reservation(policy, plan)
    row["learning_plan"]["benchmark_plan"]["data_class"] = "DECLARED_HISTORICAL"
    with pytest.raises(ValueError, match="outside policy"):
        append(path, head, row)
    assert verify(path, head)["entries"] == 1
