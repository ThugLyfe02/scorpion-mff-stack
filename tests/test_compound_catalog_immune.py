from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound.catalog import (
    product_manifest,
    publish_research_result,
    reconstruct_dataset,
    register_dataset,
)
from scorpion.compound.immune import learn_incident, run_immune_regressions
from scorpion.compound.ledger import Event, IntegrityError, Lake, utc
from scorpion.compound.operations import report

T = datetime(2026, 1, 1, tzinfo=UTC)
H = "a" * 64


def append(lake, kind, ident, *, subject="X", provenance="OBSERVED", payload=None, now=T):
    return lake.append(
        [Event(kind, "test", ident, subject, utc(T), utc(T), provenance, payload or {})], now=now
    )[0]


def test_dataset_reconstruction_and_conflict(tmp_path):
    lake = Lake(tmp_path / "data.db")
    one = append(lake, "SIGNAL", "a")
    two = append(lake, "QUOTE", "b")
    kwargs = dict(
        title="tape",
        version="1",
        cutoff=utc(T),
        code_hash=H,
        policy_hash=H,
        assumptions_hash=H,
        purpose="OBSERVED_ONLY",
        now=T,
    )
    d = register_dataset(lake, member_ids=(two, one), **kwargs)
    assert d.member_ids == (one, two)
    assert reconstruct_dataset(lake, d.evidence_event) == d
    assert register_dataset(lake, member_ids=(one, two), **kwargs) == d
    with pytest.raises(IntegrityError):
        register_dataset(lake, member_ids=(two,), **kwargs)
    with pytest.raises(ValueError):
        register_dataset(lake, member_ids=(one, one), **kwargs)


def test_dataset_causal_and_provenance_guard(tmp_path):
    lake = Lake(tmp_path / "data.db")
    hist = append(lake, "SIGNAL", "h", provenance="HISTORICAL")
    synthetic = append(lake, "SIGNAL", "s", provenance="SYNTHETIC")
    backfilled = append(lake, "QUOTE", "b", now=T + timedelta(seconds=1))
    kwargs = dict(
        title="tape",
        version="1",
        cutoff=utc(T),
        code_hash=H,
        policy_hash=H,
        assumptions_hash=H,
        now=T + timedelta(seconds=1),
    )
    for rejected in (hist, synthetic, backfilled):
        with pytest.raises(IntegrityError):
            register_dataset(lake, member_ids=(rejected,), purpose="OBSERVED_ONLY", **kwargs)
    d = register_dataset(lake, member_ids=(hist,), purpose="HISTORICAL_RESEARCH", **kwargs)
    assert d.provenance == (("HISTORICAL", 1),)


def test_research_result_and_product_boundary(tmp_path):
    lake = Lake(tmp_path / "data.db")
    one = append(lake, "SIGNAL", "a")
    d = register_dataset(
        lake,
        title="tape",
        version="1",
        cutoff=utc(T),
        code_hash=H,
        policy_hash=H,
        assumptions_hash=H,
        purpose="OBSERVED_ONLY",
        member_ids=(one,),
        now=T,
    )
    outcome = append(lake, "OUTCOME", "o", subject="experiment")
    result = publish_research_result(
        lake,
        experiment_id="experiment",
        dataset_event=d.evidence_event,
        criterion_hash=H,
        success=False,
        metrics={"effect": -1},
        evidence_ids=(outcome,),
        now=T,
    )
    assert lake.get(result).body["payload"]["success"] is False
    assert report(lake)["campaign"]["scored"] == 0
    with pytest.raises(PermissionError):
        product_manifest(lake, product="research", permitted_products=frozenset())
    sdk = product_manifest(lake, product="research", permitted_products=frozenset({"research"}))
    assert len(sdk["references"]) == 2
    assert not sdk["execution_authority"]
    assert all("payload" not in ref for ref in sdk["references"])


def test_immune_unknown_does_not_claim_repaired(tmp_path):
    lake = Lake(tmp_path / "data.db")
    incident = append(lake, "INCIDENT", "failure")
    with pytest.raises(IntegrityError):
        learn_incident(
            lake,
            incident,
            component="lake",
            failure_class="duplicate",
            desired_invariant="wrong",
            drill="duplicate_replay",
            now=T,
        )
    learn_incident(
        lake,
        incident,
        component="lake",
        failure_class="duplicate",
        desired_invariant="EXACTLY_ONCE_DATASET_MEMBERSHIP",
        drill="duplicate_replay",
        now=T,
    )
    learn_incident(
        lake,
        incident,
        component="unknown",
        failure_class="new",
        desired_invariant="NEW_INVARIANT",
        now=T,
    )
    result = run_immune_regressions(lake, campaign_id="daily", now=T)
    assert result["passed"] is True
    assert {x["state"] for x in result["antibodies"]} == {"STAGING_PASS", "NEEDS_REVIEW"}
    assert lake.records(kind="CHAOS")[0].body["provenance"] == "SYNTHETIC"
    assert run_immune_regressions(lake, campaign_id="daily", now=T) == result


def test_negative_stock_observation_is_counted(tmp_path):
    lake = Lake(tmp_path / "data.db")
    append(
        lake,
        "STOCK_OBSERVATION",
        "neg",
        provenance="HISTORICAL",
        payload={"negative_observation": True},
    )
    out = report(lake)
    assert out["negative_records"] == out["negative_stock_observations"] == 1
