"""Synthetic oracle differential tests; never a live fill or performance claim."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from random import Random

import pytest
from test_compound_execution_trials import T, campaign

from scorpion.compound import execution_truth as truth
from scorpion.compound.evidence_room import inventory
from scorpion.compound.execution import Tick, execution_grid
from scorpion.compound.ledger import IntegrityError, Lake, utc
from scorpion.compound.registered import settle


@pytest.mark.parametrize("side", [-1, 1])
def test_randomized_reference_differential(side):
    rng = Random(7361)
    origin = datetime(2026, 10, 1, 14, tzinfo=UTC)
    for i in range(80):
        ticks = []
        reference = []
        for n, ms in enumerate([-10, 50, 50, 101, 250, 500, 999, 2000, 5000, 10000]):
            if rng.random() < 0.15:
                continue
            observed = origin + timedelta(milliseconds=ms)
            received = observed + timedelta(milliseconds=rng.choice([0, 10, 100]))
            bid = round(rng.uniform(90, 110), 2)
            ask = round(bid + rng.choice([0, 0.01, 0.02, 0.05]), 2)
            depths = (rng.choice([None, 0, 1, 10]), rng.choice([None, 0, 1, 10]))
            identity = f"{i}-{n}"
            ticks.append(Tick(identity, utc(observed), utc(received), bid, ask, *depths))
            reference.append(
                truth.Quote(
                    identity, observed, received, Decimal(str(bid)), Decimal(str(ask)), *depths
                )
            )
        size = rng.choice([1, 2, 10])
        primary = execution_grid(tuple(ticks), utc(origin), side, size, 0.01, fee_bps=1)
        alternative = truth.reference(tuple(reference), origin, side, size, 0.01, 1, 10, 1000)
        assert not truth.discrepancies([asdict(x) for x in primary], alternative)


def test_sealed_audit_idempotence_stress_and_inventory(tmp_path):
    lake = Lake(tmp_path / "lake")
    rid, _, close = campaign(lake, T, 3, "oracle")
    settle(lake, rid, now=close)
    outcome = truth.audit(lake, rid, now=close + timedelta(seconds=1))
    assert outcome["status"] == "MATCHED_REFERENCE"
    assert outcome["compared_cells"] == 105
    assert outcome["matched_grids"] == 3
    assert not outcome["actual_fill_claim"] and not outcome["promotion_authority"]
    stress = {s["scenario"]: s for s in outcome["stress"]}
    assert stress["FEE_PLUS_2"]["matched_mean_clipped_delta_bps"] == pytest.approx(-4)
    assert stress["ZERO_DEPTH"]["matched"] == 0
    assert stress["ZERO_DEPTH"]["session_balanced_lower_clipped_delta_bps"] == -50
    assert stress["ZERO_DEPTH"]["session_balanced_upper_clipped_delta_bps"] == 50
    assert truth.audit(lake, rid, now=close + timedelta(seconds=2)) == outcome
    assert truth.run_due(lake)["audited"] == []
    assert inventory(lake)["independent_execution_truth"]["totals"]["matched_grids"] == 3


def test_divergence_is_durable_and_not_a_stress_pass(tmp_path, monkeypatch):
    lake = Lake(tmp_path / "lake")
    rid, _, close = campaign(lake, T, 1, "oracle")
    settle(lake, rid, now=close)
    original = truth.reference

    def corrupt(*args, **kwargs):
        rows = original(*args, **kwargs)
        rows[0]["status"] = "CORRUPTED"
        return rows

    monkeypatch.setattr(truth, "reference", corrupt)
    failure = truth.audit(lake, rid, now=close + timedelta(seconds=1))
    assert failure["status"] == "DIVERGENCE_REVIEW"
    assert failure["mismatch_fields"] == {"status": 1}
    assert failure["failure_signatures"]
    assert all(row["matched"] == 0 for row in failure["stress"])
    assert inventory(lake)["independent_execution_truth"]["status_counts"] == {"DIVERGENCE_REVIEW": 1}
    monkeypatch.setattr(truth, "reference", original)
    with pytest.raises(IntegrityError, match="immutable audit differs"):
        truth.audit(lake, rid, now=close + timedelta(seconds=2))


def test_empty_campaign_not_verified(tmp_path):
    lake = Lake(tmp_path / "lake")
    rid, _, close = campaign(lake, T, 1, "empty", populate=False)
    settle(lake, rid, now=close)
    value = truth.audit(lake, rid, now=close + timedelta(seconds=1))
    assert value["status"] == "INSUFFICIENT_SUPPORT"
    assert value["opportunities"] == 0
    assert all(row["session_balanced_lower_clipped_delta_bps"] is None for row in value["stress"])
