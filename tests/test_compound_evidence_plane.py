from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound.alpha import (
    GENES,
    Genome,
    Mechanism,
    ReturnSeries,
    alpha_decay,
    alpha_graph,
    bury,
    dependency_clusters,
    mutate,
    register,
)
from scorpion.compound.campaign import Prediction, campaign_summary, preregister, settle
from scorpion.compound.execution import (
    FillAttempt,
    Tick,
    compare_twins,
    execution_grid,
    fill_hazard,
    latency_value,
)
from scorpion.compound.learning import learn_execution, observe_market
from scorpion.compound.ledger import DatasetIdentity, Event, IntegrityError, Lake, digest, utc
from scorpion.compound.operations import (
    ResourceSample,
    capacity_health,
    capture_runtime,
    chaos_drills,
    import_exchange,
    report,
    seal_report,
)
from scorpion.compound.risk import (
    BudgetCandidate,
    Exposure,
    StressScenario,
    block_bootstrap_drawdown,
    capacity_curve,
    research_budget,
    stress_distribution,
)
from scorpion.compound.science import (
    REQUIRED,
    Experiment,
    Forecast,
    Replication,
    Review,
    allocate_compute,
    forecast,
    peer_review,
    reputation,
    require_research_action,
)

T = datetime(2026, 1, 1, tzinfo=UTC)
H = "a" * 64
ID = DatasetIdentity(H, H, H, H)


def event(kind, source_id, *, dt=T, provenance="OBSERVED", payload=None, source="test", subject="X"):
    return Event(kind, source, source_id, subject, utc(dt), utc(dt), provenance, payload or {})


def test_atomic_dedup_conflict_and_anchor(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    first = event("SIGNAL", "1")
    assert lake.append([first], now=T) == lake.append([first], now=T)
    anchor = lake.verify()
    with pytest.raises(IntegrityError):
        lake.append([event("TRADE", "2"), event("SIGNAL", "1", payload={"change": 1})], now=T)
    assert lake.verify(anchor) == anchor
    with pytest.raises(IntegrityError):
        lake.verify((1, H))
    with pytest.raises(sqlite3.IntegrityError), lake.connection() as db:
        db.execute("UPDATE compound_events SET subject='Y'")
    assert lake.backup(tmp_path / "copy.db") == anchor
    lake.append([event("TRADE", "later", dt=T + timedelta(seconds=1))], now=T + timedelta(seconds=1))
    with pytest.raises(IntegrityError):
        lake.append([event("TRADE", "backdated")], now=T)


def test_causal_snapshot_excludes_backfilled_and_synthetic(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    first = lake.append([event("QUOTE", "1", payload={"bid": 10, "ask": 11})], now=T)[0]
    lake.append(
        [event("QUOTE", "2", provenance="HISTORICAL"), event("SIGNAL", "3", provenance="SYNTHETIC")],
        now=T,
    )
    lake.append([event("SIGNAL", "4")], now=T + timedelta(seconds=1))
    assert lake.snapshot("X", utc(T)).event_ids == (first,)
    assert len(lake.snapshot("X", utc(T), observed_only=False).event_ids) == 4
    with pytest.raises(ValueError):
        lake.append([event("SIGNAL", "future", dt=T + timedelta(seconds=5))], now=T)


def test_preregister_and_score_abstention_fixed_quote_rule(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    opening = lake.append([event("QUOTE", "open", payload={"bid": 10, "ask": 10.2})], now=T)[0]
    pred = Prediction("op", "X", "model", 0.8, 20, "ABSTAIN", "uncertain", 10, ID)
    pid = preregister(lake, pred, now=T)
    assert pid == preregister(lake, pred, now=T)
    due = T + timedelta(seconds=10)
    close = lake.append([event("QUOTE", "close", dt=due, payload={"bid": 11, "ask": 11.2})], now=due)[
        0
    ]
    late = lake.append(
        [event("QUOTE", "late", dt=due + timedelta(seconds=1), payload={"bid": 12, "ask": 12.2})],
        now=due + timedelta(seconds=1),
    )[0]
    with pytest.raises(IntegrityError):
        settle(lake, pid, opening, late, now=due + timedelta(seconds=1))
    settle(lake, pid, opening, close, now=due + timedelta(seconds=1))
    summary = campaign_summary(lake)
    assert summary["preregistered"] == summary["scored"] == 1
    assert summary["brier"] == pytest.approx(0.04)
    assert summary["dispositions"] == {"ABSTAIN": 1}


def test_incomplete_campaign_does_not_claim_performance(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    lake.append([event("QUOTE", "open", payload={"bid": 10, "ask": 10.2})], now=T)
    preregister(lake, Prediction("a", "X", "m", 0.2, -10, "REJECT", "risk", 30, ID), now=T)
    out = report(lake)
    assert out["campaign"]["unscored"] == 1
    assert out["campaign"]["brier"] is None
    assert out["execution_authority"] is False


def test_alpha_cemetery_mechanism_and_lineage(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    mechanism = Mechanism(
        "temporary imbalance",
        "patient buyers",
        "forced sellers",
        ("open",),
        ("normal depth",),
        "holdout",
        "flow",
    )
    genome = Genome(tuple((key, key) for key in sorted(GENES)), mechanism, ("liquidity",))
    register(lake, genome, ID, now=T)
    child = mutate(genome, "exit", "time stop", reason="short-lived effect", mechanism=mechanism)
    evidence = lake.append([event("RESEARCH", "fail", subject=genome.identity)], now=T)[0]
    bury(lake, genome.identity, "held-out costs", evidence, ID, now=T)
    with pytest.raises(IntegrityError):
        register(lake, child, ID, now=T)
    with pytest.raises(IntegrityError):
        register(lake, child, ID, now=T, retest_reason="same dataset")
    register(lake, child, DatasetIdentity("b" * 64, H, H, H), now=T, retest_reason="new tape")
    assert len(lake.records(kind="GENOME")) == 2


def test_graph_unknowns_and_decay():
    values = {str(i).zfill(2): float(i % 3) for i in range(30)}
    a = ReturnSeries(
        "a",
        values,
        frozenset({"s"}),
        frozenset({"f"}),
        frozenset({"gap"}),
        frozenset({"r"}),
        frozenset({"l"}),
        frozenset({"c"}),
    )
    b = ReturnSeries(
        "b", values, a.signals, a.factors, a.failures, a.regimes, a.liquidity, a.crowding
    )
    edges = alpha_graph((a, b))
    assert edges[0].dependent
    assert dependency_clusters(("a", "b"), edges) == (("a", "b"),)
    assert alpha_decay(tuple([2.0] * 20 + [0.5] * 20)).status == "DECAYING"
    assert alpha_decay((1.0,)).status == "INSUFFICIENT"


def test_counterfactual_depth_and_latency():
    ticks = (
        Tick("q1", utc(T), utc(T), 100, 101, 2, 2),
        Tick("q2", utc(T + timedelta(seconds=5)), utc(T + timedelta(seconds=5)), 101, 102, 2, 2),
        Tick("q3", utc(T + timedelta(seconds=10)), utc(T + timedelta(seconds=10)), 103, 104, 2, 2),
    )
    results = execution_grid(ticks, utc(T), 1, 5, 0.01, fee_bps=1, max_age_ms=6000)
    assert len(results) == 35
    assert all(r.supported_quantity <= 2 for r in results)
    assert any(r.status == "PASSIVE_UNKNOWN" for r in results)
    assert latency_value(results)
    assert compare_twins({"a": 1}, {"a": None}, minimum=1).recommendation.startswith("INSUFFICIENT")


def test_hazard_right_censoring_and_adverse_selection():
    args = ("r", 0, 1, "deep", "low", "short")
    rows = (
        FillAttempt("a", *args, 10, True, -2),
        FillAttempt("b", *args, 20, False, None),
        FillAttempt("c", *args, 30, True, 2),
    )
    bucket = fill_hazard(rows, (40,))[40][0]
    assert bucket.fills == 2
    assert bucket.fill_probability_by_horizon == 1
    assert bucket.adverse_probability == 0.5


def test_shadow_learning_emits_assets_without_trading(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    # Simulate capture order as it would have occurred at decision time.
    observe_market(
        lake,
        source="s",
        source_id="signal",
        subject="X",
        occurred=utc(T),
        received=utc(T),
        kind="SIGNAL",
        payload={
            "hypothetical_side": 1,
            "hypothetical_size": 2,
            "tick_size": 0.01,
            "quote_source": "q",
        },
        now=T,
    )
    for i in range(11):
        dt = T + timedelta(seconds=i)
        observe_market(
            lake,
            source="q",
            source_id=str(i),
            subject="X",
            occurred=utc(dt),
            received=utc(dt),
            kind="QUOTE",
            payload={"bid": 100 + i, "ask": 101 + i, "bid_depth": 5, "ask_depth": 5},
            now=dt,
        )
    later = T + timedelta(seconds=11)
    assert learn_execution(lake, code_hash=H, policy_hash=H, fee_bps=1, now=later) == 1
    assert learn_execution(lake, code_hash=H, policy_hash=H, fee_bps=1, now=later) == 0
    cf = lake.records(kind="COUNTERFACTUAL")[0].body["payload"]
    assert len(cf["alternatives"]) == 35
    assert not cf["actual_fill_claim"]


def test_risk_scenarios_capacity_and_compute_constraints():
    result = stress_distribution(
        (Exposure("a", "c", 0.5, {"vol": 2}),),
        (StressScenario("bad", {"vol": -0.2}, 0.1), StressScenario("ok", {"vol": 0.1}, 0.9)),
        0.15,
    )
    assert result.exceedance_probability == 0.1
    candidates = tuple(BudgetCandidate(str(i), "same", 1, 1, 1, 1, 1, 1, 1) for i in range(3))
    assert sum(research_budget(candidates, 1, cluster_limit=0.4, strategy_limit=0.3).values()) == 0.4
    curve = capacity_curve(
        (100_000, 100_000_000),
        turnover=0.5,
        daily_market_dollars=1e6,
        gross_edge_bps=20,
        spread_bps=2,
        impact_coefficient_bps=10,
        participation_limit=0.2,
    )
    assert curve[0].admissible and not curve[1].admissible
    assert (
        block_bootstrap_drawdown(
            tuple([-0.01, 0.01] * 30), paths=20, path_days=30, block_days=3, threshold=0.1, seed=1
        ).paths
        == 20
    )


def test_science_no_authority_and_forecast_calibration(tmp_path):
    lake = Lake(tmp_path / "lake.db")
    forecast(lake, Forecast("e", "agent", "skeptic", 0.8, H), now=T)
    lake.append(
        [event("RESEARCH", "r", subject="e", payload={"criterion_hash": H, "success": True})], now=T
    )
    assert reputation(lake)["agent"][1] < 0.25
    with pytest.raises(PermissionError):
        require_research_action("PROMOTE")
    reviews = tuple(Review(role, role, True, H, "critique") for role in sorted(REQUIRED))
    replications = (
        Replication("rep1", H, H, H, True, True, 1),
        Replication("rep2", "b" * 64, "c" * 64, H, True, True, 1.1),
    )
    verdict = peer_review("proposer", H, reviews, replications)
    assert verdict.status == "RECOMMEND_FURTHER_SHADOW_ONLY"
    assert not verdict.execution_authority
    assert peer_review("proposer", H, reviews, replications[:1]).blockers
    ex = (Experiment("a", "family", "agent", 1, 3, 1), Experiment("b", "family", "agent", 1, 3, 1))
    assert len(allocate_compute(ex, 10, reputation(lake), family_cap=4)) == 1


def test_capture_read_only_report_and_stock_exchange(tmp_path):
    runtime = tmp_path / "runtime.db"
    with sqlite3.connect(runtime) as db:
        db.execute(
            "CREATE TABLE operator_decision_packets(packet_id,event_id,created_ts_utc,"
            "disposition,evidence_strength,system_mode)"
        )
        db.execute(
            "INSERT INTO operator_decision_packets VALUES (?,?,?,?,?,?)",
            ("p", "e", utc(T), "BLOCKED_SYSTEM", 0.1, "HALTED"),
        )
    lake = Lake(tmp_path / "lake.db")
    before = runtime.read_bytes()
    capture_runtime(lake, runtime, namespace="runtime", now=T)
    capture_runtime(lake, runtime, namespace="runtime", now=T)
    assert runtime.read_bytes() == before
    assert report(lake)["negative_records"] == 1
    payload = {"authority": "RESEARCH_ONLY", "negative_observation": True}
    obj = {
        "schema": "scorpion.research.exchange.v1",
        "kind": "STOCK_OBSERVATION",
        "subject": "X",
        "session": "2026-01-01",
        "payload": payload,
        "payload_hash": digest(payload),
        "source_id": digest({"session": "2026-01-01", "subject": "X", "payload": payload}),
        "occurred": utc(T),
        "available": utc(T),
        "research_only": True,
    }
    exchange = tmp_path / "input.jsonl"
    exchange.write_text(json.dumps(obj) + "\n")
    import_exchange(lake, exchange, now=T)
    import_exchange(lake, exchange, now=T)
    assert len(lake.records(kind="STOCK_OBSERVATION")) == 1
    first = seal_report(
        lake, session="2026-01-01", code_hash=H, policy_hash=H, assumptions_hash=H, now=T
    )
    assert first == seal_report(
        lake, session="2026-01-01", code_hash=H, policy_hash=H, assumptions_hash=H, now=T
    )
    assert all(chaos_drills().values())


def test_lead_lag_and_slo():
    with pytest.raises(ValueError):
        capacity_health((), queue_limit=10, memory_limit=10, database_slo_ms=10)
    sample = ResourceSample(1, 10, 12, 100, 20, 9, 0.95, 9, 0.2)
    assert (
        "QUEUE_PRESSURE"
        in capacity_health((sample,), queue_limit=10, memory_limit=10, database_slo_ms=10).findings
    )
