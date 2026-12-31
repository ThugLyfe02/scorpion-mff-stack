"""Prospective model, missingness, deadline and joint execution tests (synthetic)."""

from datetime import UTC, datetime, timedelta

import pytest
from test_compound_registered_evidence import P, event, pulses, quote, reg

from scorpion.compound import calibration_observatory as calibration
from scorpion.compound import capital_preservation as preservation
from scorpion.compound import decision_attribution as attribution
from scorpion.compound import direction_replication, research_admission, research_lineage
from scorpion.compound import predictive_health as health
from scorpion.compound import predictive_model as model
from scorpion.compound import predictive_trials as trials
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.registered import settle
from scorpion.compound.supervisor import Supervisor

T = datetime(2026, 10, 1, 14, tzinfo=UTC)


def synthetic(days=7, count=30):
    rows = []
    for day in range(days):
        for i in range(count):
            side = 1 if i % 2 else -1
            rows.append(
                model.Row(
                    f"{day}-{i}",
                    None,
                    f"{day:02}",
                    0.98,
                    (1.0, 1.0, float(side), 0.01, float(side), 0.2),
                    side == 1,
                    side,
                    5.0 if side == 1 else -5.0,
                    None,
                )
            )
    return rows


def test_real_recipe_learns_context_not_momentum_or_fake_win_rate():
    rows = synthetic()
    result = trials._discovery(rows, True)
    assert result["discovery_admitted"]
    assert result["model"]["name"] == "CONTEXT_CALIBRATION"
    assert result["training_matched"] == 120
    assert len(result["validation_sessions"]) == 3
    pred = {r.signal_id: model.predict(result["model"], r.features) for r in rows}
    report = model.evaluate(rows, pred)
    assert report["brier"] < 0.1 and report["raw_brier"] > 0.4
    assert report["matched_direction"] == len(rows)
    assert report["execution_lower_bps"] == 0.0  # following all doesn't beat itself
    assert report["issued_direction_accuracy"] == 1.0
    assert trials._discovery(rows, False)["model"] is None


def test_missing_forecasts_labels_and_execution_are_bounded():
    rows = [
        model.Row("a", None, "1", 0.9, None, True, 1, 20.0, None),
        model.Row("b", None, "1", 0.9, None, False, 1, -20.0, None),
        model.Row("c", None, "2", 0.9, None, None, 1, None, None),
        model.Row("d", None, "2", 0.9, None, False, 1, -10.0, None),
    ]
    # Abstain on b and c; d has no forecast, so cannot count as intentional abstention.
    report = model.evaluate(rows, {"a": 0.9, "b": 0.5, "c": 0.5})
    assert report["matched_direction"] == 2
    assert report["forecast_count"] == 3
    assert report["matched_execution"] == 2
    assert report["execution_lower_bps"] == pytest.approx(-20.0)
    assert report["execution_upper_bps"] == pytest.approx(30.0)
    assert report["issued"] == 1
    assert not all(trials._gates(report, pairs=2, days=2).values())


def register(lake, start, days, count):
    windows = [
        (start + timedelta(days=i), start + timedelta(days=i, seconds=count * 20 + 5))
        for i in range(days)
    ]
    rid = reg(
        lake,
        start=windows[0][0],
        end=windows[-1][1],
        windows=windows,
        now=start - timedelta(minutes=1),
    )
    return rid, windows, windows[-1][1] + timedelta(seconds=20)


def replay(lake, windows, count, tag, *, predict=False, miss_first=False, reverse=False):
    worker = Supervisor(lake, "p", P, tag)
    for day, (start, end) in enumerate(windows):
        for i in range(count):
            key = f"{tag}-{day}-{i}"
            t = start + timedelta(seconds=20 * i)
            pulses(lake, t, key + "-pulse")
            quote(lake, t, key + "-low", 99.0, 99.02)
            s = t + timedelta(seconds=1)
            quote(lake, s, key + "-open", 100.0, 100.02)
            side = 1 if i % 2 else -1
            event(
                lake,
                "SIGNAL",
                "runtime",
                key,
                s,
                {"hypothetical_side": side, "hypothetical_size": 1, "tick_size": 0.01},
            )
            worker.step(now=s)
            late = miss_first and day == 0 and i == 0
            if predict and not late:
                result = trials.emit_pending(lake, now=s + timedelta(milliseconds=100), limit=64)
                assert result["receipts"] == 1
                assert trials.emit_pending(lake, now=s + timedelta(milliseconds=200))["receipts"] == 0
            quote(lake, s + timedelta(seconds=5), key + "-execution", 100.0, 100.02)
            if predict and late:
                result = trials.emit_pending(lake, now=s + timedelta(seconds=6), limit=64)
                assert result["receipts"] == 0
            close = 101.0 if (side == 1) != reverse else 99.0
            quote(lake, s + timedelta(seconds=10), key + "-end", close, close + 0.02)
            worker.step(now=s + timedelta(seconds=15))
        pulses(lake, end - timedelta(seconds=1), f"{tag}-{day}-close")


def test_actual_ledger_prospective_receipts_and_late_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(trials, "TRAIN_PAIRS", 12)
    monkeypatch.setattr(trials, "TRAIN_DAYS", 3)
    monkeypatch.setattr(trials, "VALIDATION_PAIRS", 8)
    monkeypatch.setattr(trials, "VALIDATION_DAYS", 2)
    monkeypatch.setattr(trials, "TEST_PAIRS", 7)
    monkeypatch.setattr(trials, "TEST_DAYS", 2)
    lake = Lake(tmp_path / "lake")
    rid, windows, close = register(lake, T, 6, 4)
    replay(lake, windows, 4, "train")
    settle(lake, rid, now=close)
    holdout, windows, close = register(lake, T + timedelta(days=6), 2, 4)
    gateway = research_admission.run_due(
        lake, family="prediction", now=windows[0][0] - timedelta(seconds=30)
    )
    assert gateway["results"][0]["status"] == "FROZEN"
    plan = trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))
    assert plan["status"] == "FROZEN"
    assert plan["discovery"]["model"]["name"] == "CONTEXT_CALIBRATION"
    monitor = health.run_due(lake, now=windows[0][0] - timedelta(seconds=20))
    assert monitor["new_enrollments"] == 1 and monitor["pending"] == 1
    assert (
        attribution.run_due(lake, now=windows[0][0] - timedelta(seconds=10))["new_enrollments"] == 1
    )
    assert (
        preservation.run_due(lake, now=windows[0][0] - timedelta(seconds=5))["new_enrollments"] == 1
    )
    replay(lake, windows, 4, "test", predict=True, miss_first=True, reverse=True)
    settle(lake, holdout, now=close)
    score = trials.score(lake, holdout, now=close + timedelta(seconds=1))
    assert score["status"] == "REPLICATION_NOT_MET"
    assert score["metrics"]["opportunities"] == 8
    assert score["metrics"]["forecast_count"] == 7
    assert score["metrics"]["matched_direction"] == 7
    assert not score["direction_gates"]["coverage"]
    assert score["execution_authority"] is False
    assert score == trials.score(lake, holdout, now=close + timedelta(seconds=2))
    view = inventory(lake)["prospective_predictive_trials"]
    assert view["records"]["receipt"] == 7
    assert view["trials"][0]["durability_receipts"] == 7
    assert view["trials"][0]["outcome_status"] == "REPLICATION_NOT_MET"
    assert view["trials"][0]["direction_coverage"] == 7 / 8
    monitor = health.run_due(lake, now=close + timedelta(seconds=3))
    assert monitor["new_assessments"] == 1 and monitor["pending"] == 0
    latest = monitor["scopes"][0]["latest"]
    assert latest["status"] == "RESEARCH_QUARANTINE_REVIEW"
    assert "DIRECTION_COVERAGE_DEFICIT" in latest["reasons"]
    assert latest["prediction_result_id"] == score["result_id"]
    assert latest["actual_fill_claim"] is False
    assert health.run_due(lake, now=close + timedelta(seconds=4))["new_assessments"] == 0
    assert inventory(lake)["predictive_health"]["scopes"] == monitor["scopes"]
    audit = attribution.run_due(lake, now=close + timedelta(seconds=5))
    assert audit["new_scores"] == 1
    assert audit["campaigns"][0]["summary"]["decision_counts"]["UNKNOWN_DECISION"] == 1
    assert audit["campaigns"][0]["summary"]["status"] == "INSUFFICIENT_JOINT_SUPPORT"
    assert attribution.run_due(lake, now=close + timedelta(seconds=6))["new_scores"] == 0
    assert inventory(lake)["decision_attribution"]["campaigns"] == audit["campaigns"]
    preservation_result = preservation.run_due(lake, now=close + timedelta(seconds=7))
    assert preservation_result["new_scores"] == 1
    rejected = preservation_result["assessments"][0]
    assert rejected["status"] == "RESEARCH_STRESS_REVIEW_REQUIRED"
    assert "healthy_prediction" in rejected["failed_gates"]
    assert not rejected["execution_authority"]
    assert preservation.run_due(lake, now=close + timedelta(seconds=8))["new_scores"] == 0
    assert (
        inventory(lake)["capital_preservation"]["assessments"] == preservation_result["assessments"]
    )
    calibrated = calibration.audit(lake, holdout, now=close + timedelta(seconds=9))
    assert calibrated["opportunities"] == 8 and calibrated["receipts"] == 7
    all_rows = next(r for r in calibrated["strata"] if r["stratum"] == "ALL")
    assert all_rows["missing_receipt"] == 1
    assert sum(b["forecast_count"] for b in all_rows["bins"]) == 7
    assert calibration.audit(lake, holdout, now=close + timedelta(seconds=10)) == calibrated
    assert inventory(lake)["calibration_observatory"]["receipts"] == 7
    verified = direction_replication.run_due(lake, now=close + timedelta(seconds=11))
    assert verified["created"][0]["status"] == "ARITHMETIC_REPRODUCED"
    assert direction_replication.run_due(lake, now=close + timedelta(seconds=12))["created"] == []
    evidence = inventory(lake)
    assert evidence["direction_arithmetic_replication"]["arithmetically_reproduced"] == 1
    assert evidence["research_admission"]["governed_plans"] == 1
    assert any(
        x["reason"] == "direction_gates:coverage"
        for x in evidence["research_admission"]["failure_memory"]
    )
    assert len(research_lineage.run_due(lake)["audits"]) == 1
    assert research_lineage.run_due(lake)["audits"] == []
    assert inventory(lake)["research_lineage"]["unique_holdout_registrations"] == 1
    monkeypatch.setattr(model, "FOLLOW_THRESHOLD", 0.8)
    with pytest.raises(IntegrityError, match="recipe"):
        trials.score(lake, holdout)


def test_no_compatible_prior_and_empty_worker(tmp_path):
    lake = Lake(tmp_path / "lake")
    assert trials.emit_pending(lake)["processed"] == 0
    holdout, windows, _ = register(lake, T, 1, 4)
    assert (
        trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))["status"]
        == "AWAITING_COMPATIBLE_TRAINING"
    )
    with pytest.raises(IntegrityError, match="before holdout"):
        trials.freeze(lake, holdout, now=windows[0][0])


def test_production_threshold_joint_direction_and_execution_replication(tmp_path):
    """Positive control: synthetic spread carries real predictive information by construction."""
    lake = Lake(tmp_path / "lake")
    train, windows, end = register(lake, T, 7, 20)

    def reconstruct(windows, n, tag, predict=False):
        worker = Supervisor(lake, "p", P, tag)
        receipts = 0
        for day, (start, close) in enumerate(windows):
            for i in range(n):
                narrow = i % 2 == 0
                key = f"{tag}-{day}-{i}"
                t = start + timedelta(seconds=i * 20)
                pulses(lake, t, key + "-pulse")
                first = 99.8 if narrow else 90.0
                quote(lake, t, key + "-first", first, first + 0.02)
                signal_time = t + timedelta(seconds=1)
                bid, ask = (99.99, 100.01) if narrow else (99.0, 101.0)
                quote(lake, signal_time, key + "-open", bid, ask)
                event(
                    lake,
                    "SIGNAL",
                    "runtime",
                    key,
                    signal_time,
                    {"hypothetical_side": 1, "hypothetical_size": 1, "tick_size": 0.01},
                )
                worker.step(now=signal_time)
                if predict:
                    while True:
                        batch = trials.emit_pending(
                            lake, now=signal_time + timedelta(milliseconds=100), limit=128
                        )
                        receipts += batch["receipts"]
                        if batch["processed"] < 128:
                            break
                quote(lake, signal_time + timedelta(seconds=5), key + "-entry", bid, ask)
                final = 101.0 if narrow else 99.0
                quote(lake, signal_time + timedelta(seconds=10), key + "-mark", final, final + 0.02)
                worker.step(now=signal_time + timedelta(seconds=15))
            pulses(lake, close - timedelta(seconds=1), f"{tag}-{day}-close")
        return receipts

    reconstruct(windows, 20, "train")
    assert settle(lake, train, now=end)["scored"] == 140
    holdout, windows, end = register(lake, T + timedelta(days=7), 5, 12)
    plan = trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))
    assert plan["discovery"]["model"]["name"] == "CONTEXT_CALIBRATION"
    assert health.run_due(lake, now=windows[0][0] - timedelta(seconds=20))["new_enrollments"] == 1
    assert (
        attribution.run_due(lake, now=windows[0][0] - timedelta(seconds=10))["new_enrollments"] == 1
    )
    assert (
        preservation.run_due(lake, now=windows[0][0] - timedelta(seconds=5))["new_enrollments"] == 1
    )
    assert reconstruct(windows, 12, "holdout", predict=True) == 60
    settle(lake, holdout, now=end)
    result = trials.score(lake, holdout, now=end + timedelta(seconds=1))
    assert result["status"] == "JOINT_DESCRIPTIVE_REPLICATION_MET"
    assert result["metrics"]["brier"] < 0.1
    assert result["metrics"]["raw_brier"] > 0.4
    assert result["metrics"]["issued"] == 30
    assert result["metrics"]["execution_lower_bps"] == 25
    assert result["metrics"]["issued_direction_accuracy"] == 1
    monitor = health.run_due(lake, now=end + timedelta(seconds=2))
    assert monitor["new_assessments"] == 1
    assert monitor["scopes"][0]["latest"]["status"] == "DESCRIPTIVE_HEALTHY"
    audit = attribution.run_due(lake, now=end + timedelta(seconds=3))["campaigns"][0]["summary"]
    assert audit["decision_counts"]["AVOIDED_LOSS"] == 30
    assert audit["bounds_bps"]["selection_effect"] == [25, 25]
    assert audit["bounds_bps"]["joint_effect"] == [25, 25]
    assert audit["joint_identified"] == 60
    assert audit["status"] == "JOINT_MODELED_BENEFIT"
    assert audit["leave_one_session_out_joint_bounds_bps"] == [25, 25]
    qualified = preservation.run_due(lake, now=end + timedelta(seconds=4))
    assert qualified["new_scores"] == 1
    assessment = qualified["assessments"][0]
    assert assessment["status"] == "RESEARCH_STRESS_GATES_MET"
    assert all(assessment["gates"].values())
    assert len(assessment["stress"]["scenarios"]) == 18
    assert assessment["stress"]["required_scenario"]["max_shocked_decisions"] == 5
    assert assessment["stress"]["required_scenario"]["selective_mean_bounds_bps"][0] > 0
    assert qualified["graph_frontier"][0]["missing_stages"] == []
    assert not assessment["portfolio_drawdown_claim"] and not assessment["ruin_probability_claim"]
    assert not result["execution_authority"] and not result["promotion_authority"]


def test_joint_effect_bounds_preserve_shared_unknown_mark():
    # A followed delayed entry has zero selection effect even if its value is missing.
    assert attribution.effects(10.0, None, True)["selection_effect"] == [0.0, 0.0]
    # An abstention makes the final policy exactly zero: unknown slow value cancels.
    a = attribution.effects(10.0, None, False)
    assert a["joint_effect"] == [-10.0, -10.0]
    assert a["delay_effect"] == [-60.0, 40.0]
    assert a["selection_effect"] == [-50.0, 50.0]
    assert a["retrospective_regret"] == [0.0, 50.0]
    assert attribution.effects(None, None, None)["joint_effect"] == [-100.0, 100.0]
    # A good selective policy can still lose to the earlier canonical benchmark.
    b = attribution.effects(40.0, -30.0, False)
    assert b["selection_effect"] == [30.0, 30.0]
    assert b["joint_effect"] == [-40.0, -40.0]


def test_settlement_uses_one_durable_lake():
    import shlex
    from pathlib import Path

    service = Path(__file__).resolve().parents[1] / "deploy/research/scorpion-research-settle.service"
    commands = [
        shlex.split(line.split("=", 1)[1])
        for line in service.read_text().splitlines()
        if line.startswith("ExecStart=")
    ]
    assert {c[1] for c in commands} == {
        "settle-due",
        "research-admission",
        "direction-replication",
        "execution-truth",
        "capacity-observatory",
        "research-frontier",
        "regime-memory",
        "failure-replay",
        "research-lineage",
        "calibration-observatory",
        "predictive-health",
        "decision-attribution",
        "capital-preservation",
    }
    assert {c[c.index("--lake") + 1] for c in commands} == {
        "/var/lib/scorpion-research/evidence.sqlite"
    }


def test_preservation_stress_sequence_and_missing_choice():
    blocks = attribution._blocks(
        [
            ("2026-10-01", 10.0, 20.0, True),
            ("2026-10-02", 10.0, None, None),
            ("2026-10-03", 10.0, -20.0, True),
        ]
    )
    stress = preservation.stress(blocks)
    plain = stress["scenarios"][0]
    assert plain["selective_mean_bounds_bps"][0] == pytest.approx(-50 / 3)
    assert plain["normalized_path_drawdown_upper_bps_sum"] == 70
    assert plain["normalized_path_drawdown_lower_bps_sum"] == 20
    for shock in preservation.SHOCK_PERCENT:
        rows = [s for s in stress["scenarios"] if s["receipt_shock_percent"] == shock]
        assert all(
            x["selective_mean_bounds_bps"][0] >= y["selective_mean_bounds_bps"][0]
            for x, y in zip(rows, rows[1:], strict=False)
        )
    assert stress["required_scenario"]["max_shocked_decisions"] == 2
    assert stress["required_scenario"]["normalized_path_drawdown_upper_bps_sum"] >= 70
