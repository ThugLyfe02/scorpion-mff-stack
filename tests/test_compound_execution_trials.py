"""Synthetic matched-policy discipline; never use a test fixture as trading evidence."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from test_compound_registered_evidence import P, event, pulses, quote, reg

from scorpion.compound import execution_trials as trials
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.registered import settle
from scorpion.compound.supervisor import Supervisor

T = datetime(2026, 10, 1, 14, tzinfo=UTC)
FAST = ("CROSS", 50)
SLOW = ("CROSS", 500)


def synthetic_rows(n=60, sessions=5, delta=3.0):
    return [(f"day-{i % sessions}", {trials.CHAMPION: 1.0, FAST: 1.0 + delta}) for i in range(n)]


def test_fixed_pair_bounds_missingness_and_cluster_balancing():
    rows = [
        ("one", {trials.CHAMPION: 0.0, FAST: 500.0}),
        ("one", {trials.CHAMPION: 0.0}),
        ("two", {trials.CHAMPION: 0.0, FAST: -500.0}),
        ("three", {}),
    ]
    m = trials._paired(rows, FAST)
    assert m["opportunities"] == 4 and m["matched"] == 2
    assert m["coverage"] == 0.5
    assert m["session_balanced_lower_bps"] == pytest.approx(-100 / 3)
    assert m["session_balanced_upper_bps"] == pytest.approx(50 / 3)
    assert m["leave_one_session_out_min_lower_bps"] == -50
    assert m["per_session"][0]["observed_mean_bps"] == 50
    assert m["per_session"][2]["observed_mean_bps"] == -50  # alphabetical day label
    assert not all(trials._criteria(m, training=False, liveness=True).values())


def test_selector_no_per_signal_oracle_and_missingness_stops_illusory_edge():
    rows = synthetic_rows(30, 3)
    for _, values in rows[:5]:
        values[SLOW] = 1000  # spectacular but unsupported elsewhere
    selected, candidates = trials._select(rows, True)
    assert len(candidates) == 34
    assert selected == list(FAST)
    slow = next(x for x in candidates if x["action"] == list(SLOW))
    assert not slow["gates"]["coverage"]
    assert slow["session_balanced_lower_bps"] < 0
    assert trials._select(rows, False)[0] is None
    assert trials._select(rows[:29], True)[0] is None
    assert all(
        trials._criteria(
            trials._paired(synthetic_rows(), FAST), training=False, liveness=True
        ).values()
    )
    assert not all(
        trials._criteria(
            trials._paired(synthetic_rows(60, 4), FAST), training=False, liveness=True
        ).values()
    )


def campaign(lake, start, days, label, *, inversion=False, populate=True):
    windows = [
        (start + timedelta(days=i), start + timedelta(days=i, seconds=25)) for i in range(days)
    ]
    rid = reg(
        lake,
        start=windows[0][0],
        end=windows[-1][1],
        now=start - timedelta(minutes=1),
        windows=windows,
    )
    if populate:
        populate_campaign(lake, windows, label, inversion=inversion)
    return rid, windows, windows[-1][1] + timedelta(seconds=20)


def populate_campaign(lake, windows, label, *, inversion=False):
    worker = Supervisor(lake, "p", P, label)
    for i, (start, _) in enumerate(windows):
        key = f"{label}-{i}"
        pulses(lake, start, key + "-open")
        t = start + timedelta(seconds=1)
        quote(lake, t, key + "-base", 99.98, 100)
        event(
            lake,
            "SIGNAL",
            "runtime",
            key,
            t,
            {"hypothetical_side": 1, "hypothetical_size": 1, "tick_size": 0.01},
        )
        worker.step(now=t)
        price = 99.9 if inversion else 100.20
        quote(lake, t + timedelta(milliseconds=250), key + "-move", price - 0.02, price)
        quote(lake, t + timedelta(seconds=10), key + "-end", 101, 101.02)
        worker.step(now=t + timedelta(seconds=15))
        pulses(lake, start + timedelta(seconds=24), key + "-close")


def relax_for_fixture(monkeypatch):
    # Tests exercise real ledger/worker/verifier with a deliberately small sample.
    # The production recipe is tested separately with its actual 30/60 limits.
    monkeypatch.setattr(trials, "MIN_TRAIN_PAIRS", 3)
    monkeypatch.setattr(trials, "MIN_TEST_PAIRS", 5)


def test_live_shape_sealed_history_freeze_replication_and_negative_memory(tmp_path, monkeypatch):
    relax_for_fixture(monkeypatch)
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 3, "train")
    report = settle(lake, train, now=close)
    assert report["execution_evidence"]["verified_grids"] == 3
    holdout, windows, test_close = campaign(lake, T + timedelta(days=3), 5, "test", populate=False)
    now = windows[0][0] - timedelta(seconds=30)
    due = trials.run_due(lake, now=now)
    assert due["frozen"][0]["status"] == "FROZEN"
    plan = trials.freeze(lake, holdout, now=now)
    assert plan["training_registration"] == train
    assert plan["chosen_action"] in [
        ["CROSS", 50],
        ["CROSS", 100],
        ["MID_PLUS_1", 50],
        ["MID_PLUS_1", 100],
        ["MID_PLUS_2", 50],
        ["MID_PLUS_2", 100],
    ]
    assert plan["status"] == "FROZEN" and not plan["promotion_authority"]
    assert trials.score(lake, holdout, now=now)["status"] == "AWAITING_HOLDOUT_SETTLEMENT"
    # Reverse the modeled relationship in test: no substitution of a better action.
    populate_campaign(lake, windows, "test", inversion=True)
    settle(lake, holdout, now=test_close)
    scored = trials.score(lake, holdout, now=test_close + timedelta(seconds=1))
    assert scored["status"] == "REPLICATION_NOT_MET"
    assert scored["chosen_action"] == plan["chosen_action"]
    assert scored["metrics"]["matched"] == 5
    assert scored["metrics"]["session_balanced_lower_bps"] < 0
    assert not scored["actual_fill_claim"] and not scored["statistical_significance_claim"]
    assert trials.score(lake, holdout, now=test_close + timedelta(seconds=2)) == scored
    assert trials.run_due(lake, now=test_close + timedelta(seconds=3))["scored"] == []
    view = inventory(lake)["prospective_execution_trials"]
    assert view["settled"] == 1 and view["result_statuses"] == {"REPLICATION_NOT_MET": 1}
    assert view["result_ids"] == [scored["result_id"]]


def test_freeze_is_transactional_and_small_sample_failure_persists(tmp_path):
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 1, "train")
    settle(lake, train, now=close)
    holdout, windows, test_close = campaign(lake, T + timedelta(days=1), 1, "test", populate=False)
    now = windows[0][0] - timedelta(seconds=30)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: trials.freeze(lake, holdout, now=now), range(4)))
    assert len({r["trial_id"] for r in results}) == 1
    assert results[0]["status"] == "NO_ADMISSIBLE_CHALLENGER"
    assert results[0]["chosen_action"] is None
    populate_campaign(lake, windows, "test")
    settle(lake, holdout, now=test_close)
    scored = trials.run_due(lake, now=test_close + timedelta(seconds=1))["scored"]
    assert scored[0]["status"] == "NO_CHALLENGER_SELECTED"


def test_late_or_incompatible_holdout_cannot_be_selected(tmp_path):
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 1, "train")
    settle(lake, train, now=close)
    hstart = T + timedelta(days=1)
    incompatible = reg(
        lake,
        start=hstart,
        end=hstart + timedelta(seconds=20),
        now=hstart - timedelta(minutes=1),
        pipeline="different",
    )
    assert (
        trials.freeze(lake, incompatible, now=hstart - timedelta(seconds=1))["status"]
        == "AWAITING_COMPATIBLE_TRAINING"
    )
    with pytest.raises(IntegrityError, match="before holdout"):
        trials.freeze(lake, incompatible, now=hstart)


def test_recipe_upgrade_does_not_rewrite_frozen_trials(tmp_path, monkeypatch):
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 1, "train")
    settle(lake, train, now=close)
    holdout, windows, _ = campaign(lake, T + timedelta(days=1), 1, "test", populate=False)
    trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))
    monkeypatch.setattr(trials, "CAP_BPS", 100.0)
    with pytest.raises(IntegrityError, match="recipe"):
        trials.score(lake, holdout)


def test_replicated_modeled_challenger_remains_research_only(tmp_path, monkeypatch):
    relax_for_fixture(monkeypatch)
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 3, "train")
    settle(lake, train, now=close)
    holdout, windows, test_close = campaign(lake, T + timedelta(days=3), 5, "test", populate=False)
    plan = trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))
    assert plan["status"] == "FROZEN"
    populate_campaign(lake, windows, "test")
    settle(lake, holdout, now=test_close)
    score = trials.score(lake, holdout, now=test_close + timedelta(seconds=1))
    assert score["status"] == "DESCRIPTIVE_REPLICATION_MET"
    assert all(score["gates"].values())
    assert score["execution_authority"] is False
    assert score["promotion_authority"] is False
    assert score["actual_fill_claim"] is False
    assert score["statistical_significance_claim"] is False


def test_same_market_session_is_not_disjoint_training(tmp_path):
    lake = Lake(tmp_path / "lake")
    train, _, close = campaign(lake, T, 1, "train")
    settle(lake, train, now=close)
    holdout, windows, _ = campaign(lake, T + timedelta(hours=1), 1, "test", populate=False)
    result = trials.freeze(lake, holdout, now=windows[0][0] - timedelta(seconds=30))
    assert result["status"] == "AWAITING_COMPATIBLE_TRAINING"
