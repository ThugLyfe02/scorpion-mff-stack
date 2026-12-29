from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_compounding_pipeline import S, T, calibration_fixture, cohort, signed, token

from scorpion import institutional_execution_memory as em
from scorpion import institutional_learning_rules as lr
from scorpion.institutional_asset_catalog import (
    catalog,
    claim_status,
    execution_profile,
    execution_regime_profile,
)
from scorpion.institutional_asset_journal import append, export, initialize, verify
from scorpion.institutional_compounding_cli import execute
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def journal(tmp: Path) -> Path:
    tmp.chmod(0o700)
    path = tmp / "memory.db"
    initialize(path)
    return path


def learning(index: int = 0, probability: int = 100000, freeze: int = T) -> tuple[Any, ...]:
    original = cohort(index, probability)
    benchmark = original["plan"]
    benchmark["declared_freeze_ns"] = freeze
    plan = {"schema": lr.PLAN, "authority": "RESEARCH_ONLY", "benchmark_plan": benchmark,
            "context_sha256": "c"*64, "candidate": "b"*64, "minimum_gain_ppm": 10000,
            "minimum_coverage_ppm": 800000, "cooldown_ns": 100}
    evidence = {"forecasts": original["forecasts"], "outcomes": original["outcomes"]}
    return plan, evidence, original["as_of_ns"]


def test_failure_memory_recomputes_and_blocks_repeat(tmp_path: Path) -> None:
    path = journal(tmp_path)
    plan, evidence, end = learning()
    _, head = run(path, GENESIS, plan, as_of_ns=T)
    next_plan, _, _ = learning(1, freeze=T+50)
    assert claim_status(path, head, next_plan, as_of_ns=T)["action"] == "UNRESOLVED_COHORT_DENIED"
    with pytest.raises(ValueError, match="already active"):
        append(path, head, next_plan)
    result = lr.resolve(plan, evidence, end)
    assert result["disposition"] == "GAIN_THRESHOLD_MISSED"
    with pytest.raises(ValueError, match="through wrapper"):
        append(path, head, result["benchmark"])
    bad = deepcopy(result)
    bad["disposition"] = "THRESHOLD_MET_REVIEW_ONLY"
    bad["report_sha256"] = stable_hash({k: v for k, v in bad.items() if k != "report_sha256"})
    with pytest.raises(ValueError, match="recomputed"):
        append(path, head, bad)
    result, new = run(path, head, {"schema": "scorpion.learning-finalize-input.v1",
                                   "authority": "RESEARCH_ONLY",
                                   "learning_plan_sha256": stable_hash(plan), "evidence": evidence},
                      as_of_ns=end)
    assert verify(path, new)["learning_results"] == 1
    assert export(path, new, 2) == result
    with pytest.raises(ValueError, match="expected head"):
        verify(path, head)
    with pytest.raises(ValueError, match="finalized"):
        append(path, new, result)
    next_plan, _, _ = learning(1, freeze=end+10)
    assert claim_status(path, new, next_plan, as_of_ns=end)["action"] == "COOLDOWN_DENIED"
    with pytest.raises(ValueError, match="cooldown"):
        append(path, new, next_plan)
    next_plan["benchmark_plan"]["declared_freeze_ns"] = end+100
    assert claim_status(path, new, next_plan, as_of_ns=end)["action"] == (
        "FRESH_EVIDENCE_REVALIDATION_REVIEW")
    next_plan["minimum_gain_ppm"] = 0
    with pytest.raises(ValueError, match="rules cannot drift"):
        append(path, new, next_plan)


def test_missing_labels_stay_inconclusive_and_consumed(tmp_path: Path) -> None:
    path = journal(tmp_path)
    plan, evidence, end = learning()
    head = append(path, GENESIS, plan)
    evidence["outcomes"].pop()
    result = lr.resolve(plan, evidence, end)
    assert result["disposition"] == "INCONCLUSIVE"
    final = append(path, head, result)
    with pytest.raises(ValueError, match="finalized"):
        append(path, final, result)
    report = catalog(path, final, as_of_ns=end)
    assert report["research_coverage"] == [{"data_class": "SYNTHETIC", "coverage": None}]
    assert report["external_release_authorized"] is False


def test_coverage_shortfall_not_a_win() -> None:
    plan, evidence, end = learning(probability=900000)
    evidence["forecasts"] = [f for f in evidence["forecasts"] if f["model"] == "a"*64]
    assert lr.resolve(plan, evidence, end)["disposition"] == "COVERAGE_SHORTFALL"


def execution_inputs(tmp: Path) -> tuple[Any, ...]:
    source, supervisor, observer, plan, obs = calibration_fixture(tmp)
    reviewer = Ed25519PrivateKey.generate()
    return source, supervisor, observer, reviewer, plan, obs


def execution_entry(supervisor: Any, observer: Any, reviewer: Any,
                    plan: dict[str, Any]) -> dict[str, Any]:
    return {"schema": em.PLAN, "authority": "RESEARCH_ONLY",
            "plan": signed(supervisor, "supervisor", plan), "plan_pin": stable_hash(plan),
            "supervisor_key": supervisor.public_key().public_bytes_raw().hex(),
            "observer_key": observer.public_key().public_bytes_raw().hex(),
            "archive_reviewer_key": reviewer.public_key().public_bytes_raw().hex(),
            "account_pin": plan["account_pin"], "model_revision_sha256": "d"*64}


def finalized_input(source: Any, supervisor: Any, observer: Any, reviewer: Any,
                    plan: dict[str, Any], obs: dict[str, Any], clock: int) -> tuple[Any, ...]:
    registered = execution_entry(supervisor, observer, reviewer, plan)
    capture = {"journal": str(source.journal), "policy": source.policy,
               "policy_pin": source.policy_pin, "external_head": source.external_head}
    observation = signed(observer, "observer", obs)
    inner = {"schema": "scorpion.twin-calibration-input.v1", "authority": "RESEARCH_ONLY",
             "captures": [capture], "plan": registered["plan"], "observation": observation,
             "plan_pin": registered["plan_pin"], "supervisor_key": registered["supervisor_key"],
             "observer_key": registered["observer_key"], "account_pin": registered["account_pin"]}
    result = execute(inner, clock)
    review = {"schema": "scorpion.execution-memory-review.v1",
              "memory_plan_sha256": stable_hash(registered), "report_sha256": result["report_sha256"],
              "reviewed_ns": clock+1, "decision": "ADMIT_RESEARCH_DIAGNOSTIC"}
    signature = reviewer.sign(em.archive_signing_bytes(review)).hex()
    return registered, {"schema": "scorpion.execution-memory-finalize-input.v1",
                        "authority": "RESEARCH_ONLY", "memory_plan_sha256": stable_hash(registered),
                        "observation": observation, "captures": [capture],
                        "calibration_as_of_ns": clock,
                        "archive_review": review, "archive_signature": signature}, result


def test_execution_memory_recompute_and_archive(tmp_path: Path) -> None:
    path = journal(tmp_path)
    sub = tmp_path / "capture"
    sub.mkdir(mode=0o700)
    source, supervisor, observer, reviewer, plan, obs = execution_inputs(sub)
    registered, manifest, report = finalized_input(
        source, supervisor, observer, reviewer, plan, obs, T+1000)
    _, head = run(path, GENESIS, registered, as_of_ns=T)
    assert execution_profile(path, head, model_revision="d"*64, account_pin="a"*64,
                             data_class="SYNTHETIC", as_of_ns=T)["unresolved_cohorts"] == 1
    result, final = run(path, head, manifest, as_of_ns=T+1001)
    assert result["report"] == report
    assert verify(path, final)["execution_memory_results"] == 1
    assert export(path, final, 2) == result
    profile = execution_profile(path, final, model_revision="d"*64, account_pin="a"*64,
                                data_class="SYNTHETIC", as_of_ns=T+1001)
    assert profile["complete_cohorts"] == 1
    assert profile["equal_cohort_mean_sensitivity_distance"] is None
    with pytest.raises(ValueError, match="finalized"):
        append(path, final, result)


@pytest.mark.parametrize("fault", ["wrong_signer", "tampered_aggregate", "fake_fill", "early_review"])
def test_execution_memory_refuses_adversarial_result(tmp_path: Path, fault: str) -> None:
    path = journal(tmp_path)
    sub = tmp_path / "capture"
    sub.mkdir(mode=0o700)
    source, supervisor, observer, reviewer, plan, obs = execution_inputs(sub)
    registered, manifest, report = finalized_input(
        source, supervisor, observer, reviewer, plan, obs, T+1000)
    head = append(path, GENESIS, registered)
    result = {"schema": em.RESULT, "authority": "RESEARCH_ONLY",
              "memory_plan_sha256": stable_hash(registered), "observation": manifest["observation"],
              "report": report, "archive_review": manifest["archive_review"],
              "archive_signature": manifest["archive_signature"]}
    if fault == "wrong_signer":
        result["archive_signature"] = supervisor.sign(
            em.archive_signing_bytes(result["archive_review"])).hex()
    elif fault == "early_review":
        result["archive_review"]["reviewed_ns"] = T
    else:
        if fault == "tampered_aggregate":
            result["report"]["mean_sensitivity_distance"] = {"numerator": 0, "denominator": 1}
        else:
            result["report"]["rows"][0]["observed_quantity"] = 5
        report["report_sha256"] = stable_hash({
            k: v for k, v in report.items() if k != "report_sha256"})
        result["archive_review"]["report_sha256"] = report["report_sha256"]
        result["archive_signature"] = reviewer.sign(
            em.archive_signing_bytes(result["archive_review"])).hex()
    with pytest.raises(ValueError):
        append(path, head, result)
    assert verify(path, head)["execution_memory_results"] == 0


def test_execution_profile_multiple_cohorts_and_no_favorable_subset(tmp_path: Path) -> None:
    path = journal(tmp_path)
    sub = tmp_path / "capture"
    sub.mkdir(mode=0o700)
    source, supervisor, observer, reviewer, original_plan, original_obs = execution_inputs(sub)
    head = GENESIS
    for i in range(4):
        plan, obs = deepcopy(original_plan), deepcopy(original_obs)
        shift = i*2000
        plan["campaign"] = token(10000+i)
        plan["frozen_ns"] += shift
        for seq, (row, order) in enumerate(zip(plan["cases"], obs["orders"], strict=True)):
            case = token(20000+i*10+seq)
            row["scenario"]["identity"] = order["case"] = case
            row["scenario"]["decision_ns"] += shift
            row["scenario"]["max_book_age_ns"] = S
            row["client_order_sha256"] = order["client_order_sha256"] = stable_hash(("client", case))
            order["broker_order_sha256"] = stable_hash(("broker", case))
            order["source_sha256"] = stable_hash(("obs", case))
            order["submitted_ns"] += shift
            order["terminal_ns"] += shift
        obs["observed_ns"] += shift
        obs["plan_sha256"] = stable_hash(plan)
        if i == 3:
            obs["orders"].pop()
        registered, manifest, _ = finalized_input(
            source, supervisor, observer, reviewer, plan, obs, T+1000+shift)
        head = append(path, head, registered)
        _, head = run(path, head, manifest, as_of_ns=T+1001+shift)
        profile = execution_profile(path, head, model_revision="d"*64, account_pin="a"*64,
                                    data_class="SYNTHETIC", as_of_ns=T+1001+shift)
        strata = execution_regime_profile(path, head, model_revision="d"*64, account_pin="a"*64,
                                          data_class="SYNTHETIC", as_of_ns=T+1001+shift)["strata"]
        assert len(strata) == 1
        assert strata[0]["cohorts"] == i+1
        assert strata[0]["configured_delay_bucket"] == "SUB_MILLISECOND"
        if i == 2:
            assert strata[0]["equal_cohort_mean_distance"] == {"numerator": 1, "denominator": 5}
            assert profile["equal_cohort_mean_sensitivity_distance"] == {
                "numerator": 1, "denominator": 5}
        if i == 3:
            assert strata[0]["equal_cohort_mean_distance"] is None
            assert strata[0]["comparable_cases"] == 19
            assert profile["incomplete_cohorts"] == 1
            assert profile["equal_cohort_mean_sensitivity_distance"] is None
