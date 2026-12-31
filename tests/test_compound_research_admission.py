from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound import blind_direction, predictive_model
from scorpion.compound import research_admission as admission
from scorpion.compound.ledger import Event, IntegrityError, Lake, digest, utc

T = datetime(2026, 10, 1, 12, tzinfo=UTC)


def registration(lake, name, start, end):
    stamp = utc(T)
    payload = {"interval": [utc(start), utc(end)]}
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        eid = Lake._insert(
            db,
            Event(
                "CAMPAIGN_REGISTRATION",
                admission.CAMPAIGN_SOURCE,
                name,
                name,
                stamp,
                stamp,
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return eid


def test_concurrent_overlap_and_durable_idempotence(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    a = registration(lake, "a", T + timedelta(days=1), T + timedelta(days=2))
    b = registration(lake, "b", T + timedelta(days=1, hours=1), T + timedelta(days=3))
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda rid: admission.reserve(lake, rid, now=T), (a, b)))
    assert {r.body["payload"]["status"] for r in results} == {
        "ADMITTED_SHARED_COHORT",
        "QUARANTINED_OVERLAP",
    }
    for rid, result in zip((a, b), results, strict=True):
        assert admission.reserve(lake, rid, now=T + timedelta(days=4)) == result
    inv = admission.inventory(list(lake.records()))
    assert inv["admission_dispositions"] == {"ADMITTED_SHARED_COHORT": 1, "QUARANTINED_OVERLAP": 1}
    assert inv["execution_authority"] is False
    lake.verify()


def test_boundary_nonoverlap_expiry_and_novelty(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    a = registration(lake, "a", T + timedelta(days=1), T + timedelta(days=2))
    b = registration(lake, "b", T + timedelta(days=2), T + timedelta(days=3))
    c = registration(lake, "c", T + timedelta(hours=1), T + timedelta(hours=2))
    assert admission.reserve(lake, a, now=T).body["payload"]["status"] == "ADMITTED_SHARED_COHORT"
    assert admission.reserve(lake, b, now=T).body["payload"]["status"] == "ADMITTED_SHARED_COHORT"
    assert (
        admission.reserve(lake, c, now=T + timedelta(hours=1)).body["payload"]["status"]
        == "EXPIRED_NO_ADMISSION"
    )
    h, j = digest("h"), digest("j")
    memory = {
        "epistemic_memory": [
            {"family": "execution", "scope_hash": h, "recipe_hash": j, "distinct_holdouts": 4}
        ]
    }
    proposals = [
        {"family": f, "scope_hash": h, "recipe_hash": j, "cost_cents": 100, "opportunities": 50}
        for f in ("execution", "prediction")
    ]
    result = admission.marginal_priority(memory, proposals, budget_cents=100)
    assert result["selected"][0]["family"] == "prediction"
    assert result["deferred"][0]["prior_cohort_attempts"] == 4
    with pytest.raises(ValueError):
        admission.marginal_priority(memory, proposals * 2, budget_cents=100)


def test_independent_arithmetic_matches_production_with_unknowns():
    rows = [
        ("d1", 0.9, 0.1, False),
        ("d1", 0.3, 0.7, None),
        ("d2", None, 0.8, True),
        ("d2", 0.9, None, False),
        ("d3", 0.5, 0.8, True),
    ]
    packet = blind_direction.packet(rows)
    independent = blind_direction.evaluate(packet)
    model_rows = [
        predictive_model.Row(str(i), None, d, b, None, y, 1, None, None)
        for i, (d, b, _, y) in enumerate(rows)
    ]
    predictions = {str(i): p for i, (_, _, p, _) in enumerate(rows) if p is not None}
    original = predictive_model.evaluate(model_rows, predictions)
    assert blind_direction.discrepancies(original, independent["metrics"]) == []
    assert independent["metrics"]["opportunities"] == 5
    assert independent["metrics"]["matched_direction"] == 2
    assert blind_direction.discrepancies(
        {**original, "matched_direction": 99}, independent["metrics"]
    ) == ["matched_direction"]
    packet["rows"][0][2] = 0.95
    with pytest.raises(IntegrityError):
        blind_direction.evaluate(packet)
