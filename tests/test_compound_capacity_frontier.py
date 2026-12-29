from datetime import timedelta

import pytest
from test_compound_execution_trials import T, campaign

from scorpion.compound import capacity_observatory as capacity
from scorpion.compound import execution_truth as truth
from scorpion.compound import research_frontier as frontier
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import Lake
from scorpion.compound.registered import settle


def test_capacity_curve_keeps_scope_and_missing_denominator(tmp_path):
    lake = Lake(tmp_path / "lake")
    rid, _, close = campaign(lake, T, 3, "capacity")
    settle(lake, rid, now=close)
    truth.audit(lake, rid, now=close + timedelta(seconds=1))
    report = capacity.audit(lake, rid, now=close + timedelta(seconds=2))
    assert report["opportunities"] == 3
    assert not report["aum_capacity_claim"]
    assert len(report["curves"]) == 6
    supported = [r["full_size_round_trip_supported"] for r in report["curves"]]
    assert supported == sorted(supported, reverse=True)
    assert report == capacity.audit(lake, rid, now=close + timedelta(seconds=3))
    assert inventory(lake)["displayed_capacity"]["campaigns"] == 1


def test_capacity_unknown_is_not_zero_or_known():
    values = [
        ("d", 1, None),
        (
            "d",
            1,
            {
                "status": "NO_DISPLAYED_DEPTH",
                "supported_quantity": 0,
                "exit_supported_quantity": None,
                "economic_value_bps": None,
            },
        ),
    ]
    row = capacity.summarize(values)
    assert row["known_full_size_support"] == 1
    assert row["unknown_full_size_support"] == 1
    assert row["session_balanced_full_size_support_bounds"] == [0, 0.5]


def test_negative_evidence_produces_one_ticket_and_no_actual_compute_spend(tmp_path, monkeypatch):
    lake = Lake(tmp_path / "lake")
    original = truth.reference

    def corrupted(*args, **kwargs):
        result = original(*args, **kwargs)
        result[0]["status"] = "CORRUPT"
        return result

    monkeypatch.setattr(truth, "reference", corrupted)
    for i in range(2):
        rid, _, close = campaign(lake, T + timedelta(days=i), 1, f"failure-{i}")
        settle(lake, rid, now=close)
        truth.audit(lake, rid, now=close + timedelta(seconds=1))
        assert (
            capacity.audit(lake, rid, now=close + timedelta(seconds=2))["status"]
            == "INSUFFICIENT_VERIFIED_INPUTS"
        )
        frontier.run_due(lake, now=close + timedelta(seconds=3))
    data = inventory(lake)["failure_research_frontier"]
    assert data["registered_tickets"] == 1
    assert data["duplicate_report_occurrences_consolidated"] == 1
    assert data["source_report_occurrences"] == 2
    key = data["tickets"][0]["ticket_key"]
    budget = frontier.budget_plan(data, {key: 200}, 400, family_cap_cents=150)
    assert budget["proposed"] == [] and budget["actual_spend_cents"] is None
    assert frontier.budget_plan(data, {key: 200}, 400, family_cap_cents=250)["remaining_cents"] == 200
    assert not frontier.run_due(lake)["created"]
    with pytest.raises(ValueError, match="cost estimates"):
        frontier.budget_plan(data, {"unknown": 1}, 400, family_cap_cents=250)
