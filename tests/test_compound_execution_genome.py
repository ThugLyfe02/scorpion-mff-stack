"""Adversarial genome tests. All numerical campaigns are synthetic research fixtures."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from test_compound_registered_evidence import P, event, pulses, quote, reg

from scorpion.compound import execution_genome as g
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.registered import settle
from scorpion.compound.supervisor import Supervisor

T = datetime(2026, 10, 1, 14, tzinfo=UTC)
FAST = ("CROSS", 50)
SLOW = ("CROSS", 500)
CHAMPION = g.trials.CHAMPION


def rows(days=12, *, inversion=False):
    result = []
    for day in range(days):
        for regime in ("TIGHT_DEEP", "WIDE_DEEP"):
            for i in range(12):
                preferred = FAST if regime == "TIGHT_DEEP" else SLOW
                values = {CHAMPION: 0.0, FAST: -5.0, SLOW: -5.0}
                values[preferred] = -10.0 if inversion else 10.0
                result.append(g.Row(f"{day}-{regime}-{i}", f"{day:02}", regime, None, values))
    return result


def test_context_specialization_beats_fixed_without_holdout_oracle():
    discovery = g.discover(rows(), True)
    assert discovery["status"] == "FROZEN"
    genome = discovery["frozen_genome"]
    assert genome["TIGHT_DEEP"] == list(FAST)
    assert genome["WIDE_DEEP"] == list(SLOW)
    assert genome["TIGHT_THIN"] == list(CHAMPION)
    assert g._dispatch(g.UNKNOWN, genome) == CHAMPION
    assert not set(discovery["fit_sessions"]) & set(discovery["validation_sessions"])
    assert all(discovery["validation"]["gates"]["active_genes"].values())
    fixed = g._action(discovery["fixed_comparator"])
    holdout = g._comparison(rows(5), genome, fixed, pairs=60, days=5, live=True)
    assert holdout["passed"]
    assert holdout["against_champion"]["session_balanced_lower_bps"] == 10
    assert holdout["against_fixed"]["session_balanced_lower_bps"] > 0
    reversed_result = g._comparison(
        rows(5, inversion=True), genome, fixed, pairs=60, days=5, live=True
    )
    assert not reversed_result["passed"]
    assert reversed_result["against_champion"]["session_balanced_upper_bps"] == -10
    assert genome["TIGHT_DEEP"] == list(FAST)


def test_missingness_active_gene_support_and_liveness_block_replication():
    genome = g.discover(rows(), True)["frozen_genome"]
    damaged = [
        g.Row(r.signal_id, r.day, r.regime, None, {CHAMPION: 0.0}) if r.regime == "WIDE_DEEP" else r
        for r in rows(5)
    ]
    m = g._comparison(damaged, genome, CHAMPION, pairs=60, days=5, live=True)
    assert not m["passed"]
    assert m["against_champion"]["missing"] == 60
    assert m["against_champion"]["session_balanced_lower_bps"] == -20
    assert not m["gates"]["active_genes"]["WIDE_DEEP"]
    absent = [r for r in rows(5) if r.regime == "TIGHT_DEEP"]
    assert not g._comparison(absent, genome, CHAMPION, pairs=60, days=5, live=True)["passed"]
    assert g.discover(rows(), False)["frozen_genome"] is None
    assert g.discover(rows(2), True)["frozen_genome"] is None


def test_unknown_fallback_missing_quote_is_not_known_zero():
    r = g.Row("s", "day", g.UNKNOWN, None, {})
    m = g._pair([r], {"TIGHT_DEEP": list(FAST)})
    assert m["matched"] == 0
    assert m["session_balanced_lower_bps"] == -g.CAP
    assert m["session_balanced_upper_bps"] == g.CAP


def test_context_is_strictly_pre_signal_and_valid_depth(tmp_path):
    lake = Lake(tmp_path / "lake")
    quote(lake, T, "base", 99.98, 100)
    signal = event(
        lake,
        "SIGNAL",
        "runtime",
        "s",
        T,
        {"hypothetical_side": 1, "hypothetical_size": 1, "tick_size": 0.01},
    )
    s = lake.get(signal)
    pre = lake.records(kind="QUOTE")[0]
    assert g.context(s, pre, max_age_ms=1000) == ("TIGHT_DEEP", pre.event_id)
    quote(lake, T, "after-signal", 90, 100)
    with pytest.raises(IntegrityError, match="noncausal"):
        g.context(s, lake.records(kind="QUOTE")[-1], max_age_ms=1000)
    assert g.context(s, None, max_age_ms=1000) == (g.UNKNOWN, None)


def capture(lake, start, days):
    windows = [
        (start + timedelta(days=i), start + timedelta(days=i, seconds=50)) for i in range(days)
    ]
    rid = reg(
        lake, start=start, end=windows[-1][1], now=start - timedelta(minutes=1), windows=windows
    )
    return rid, windows, windows[-1][1] + timedelta(seconds=25)


def populate(lake, windows, tag, *, reverse=False):
    worker = Supervisor(lake, "p", P, tag)
    for day, (start, _) in enumerate(windows):
        pulses(lake, start, f"{tag}-{day}-open")
        for i, wide in enumerate((False, True)):
            t = start + timedelta(seconds=1 + i * 24)
            key = f"{tag}-{day}-{i}"
            # Tight prefers immediate crossing; wide prefers 500ms. Cross 250ms is benchmark.
            spread = 1.0 if wide else 0.02
            base = 100.0 if not reverse else 100.4
            quote(lake, t, key + "-base", base - spread, base)
            event(
                lake,
                "SIGNAL",
                "runtime",
                key,
                t,
                {
                    "hypothetical_side": 1,
                    "hypothetical_size": 1,
                    "tick_size": 0.01,
                },
            )
            worker.step(now=t)
            champion = 100.20
            slow = (99.80 if wide else 100.20) if not reverse else 100.50
            quote(lake, t + timedelta(milliseconds=250), key + "-champ", champion - spread, champion)
            quote(lake, t + timedelta(milliseconds=500), key + "-slow", slow - spread, slow)
            quote(lake, t + timedelta(seconds=10), key + "-end", 101, 101.02)
            worker.step(now=t + timedelta(seconds=15))
            pulses(lake, start + timedelta(seconds=24 + i * 24), key + "-pulse")


def test_real_ledger_freeze_score_transaction_and_failure_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "FIT_PAIRS", 3)
    monkeypatch.setattr(g, "VALIDATION_PAIRS", 6)
    monkeypatch.setattr(g, "HOLDOUT_PAIRS", 10)
    lake = Lake(tmp_path / "lake")
    train, windows, close = capture(lake, T, 6)
    populate(lake, windows, "train")
    report = settle(lake, train, now=close)
    assert report["execution_evidence"]["verified_grids"] == 12
    holdout, windows, close = capture(lake, T + timedelta(days=6), 5)
    now = windows[0][0] - timedelta(seconds=30)
    with ThreadPoolExecutor(max_workers=3) as pool:
        plans = list(pool.map(lambda _: g.freeze(lake, holdout, now=now), range(3)))
    assert len({p["plan_id"] for p in plans}) == 1
    plan = plans[0]
    assert plan["discovery"]["status"] == "FROZEN"
    assert plan["training_registration"] == train
    assert g.score(lake, holdout, now=now)["status"] == "AWAITING_HOLDOUT_SETTLEMENT"
    populate(lake, windows, "holdout", reverse=True)
    settle(lake, holdout, now=close)
    scored = g.score(lake, holdout, now=close + timedelta(seconds=1))
    assert scored["status"] == "GENOME_REPLICATION_NOT_MET"
    assert scored["failure_signatures"]
    assert g.score(lake, holdout, now=close + timedelta(seconds=2)) == scored
    assert not g.run_due(lake, now=close + timedelta(seconds=3))["scored"]
    report = inventory(lake)["liquidity_execution_genome"]
    assert report["settled"] == 1 and report["failure_memory"]
    assert report["distinct_gene_hypotheses"] == 4 * (len(g.trials.ACTIONS) - 1)
    assert report["gene_cemetery_top_recurring"]
    assert not report["execution_authority"] and not report["promotion_authority"]
    monkeypatch.setattr(g, "CAP", 100.0)
    with pytest.raises(IntegrityError, match="recipe"):
        g.score(lake, holdout)
