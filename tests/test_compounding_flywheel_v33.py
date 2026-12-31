from datetime import UTC, date, datetime
from decimal import Decimal

from scorpion.asset_emission import emit_latency_assets
from scorpion.compounding_assets import (
    StrategyGenome,
    bury_strategy,
    register_strategy,
    summarize_assets,
)
from scorpion.daily_manifest import build_daily_manifest
from scorpion.failure_learning import Incident, learn_incident
from scorpion.latency_value import (
    LatencyAxis,
    LatencyMarginalValue,
    LatencyValueReport,
)
from scorpion.replication_gate import ReplicationResult, evaluate_replication
from scorpion.strategy_topology import cemetery_collision

H = "a" * 64


def test_cemetery_blocks_equivalent_research(tmp_path):
    path = tmp_path / "x.db"
    now = datetime(2026, 12, 19, tzinfo=UTC)
    genes = (("trigger", "gap"), ("exit", "close"))
    register_strategy(
        path,
        StrategyGenome("dead", "", H, H, genes),
        now=now,
    )
    bury_strategy(
        path,
        strategy_id="dead",
        death_reason="costs",
        falsification_hash=H,
        evidence_hash=H,
        now=now,
    )
    register_strategy(
        path,
        StrategyGenome("candidate", "", H, H, genes),
        now=now,
    )
    assert cemetery_collision(path, "candidate")[0].economically_equivalent


def test_replication_requires_independent_implementation():
    first = ReplicationResult("e", "i1", "d1", 0.10, 1)
    second = ReplicationResult("e", "i2", "d2", 0.11, 1)
    same_code = ReplicationResult("e", "i1", "d2", 0.11, 1)
    assert evaluate_replication((first, second)).passed
    assert not evaluate_replication((first, same_code)).passed


def test_incident_becomes_antibody_and_chaos_case(tmp_path):
    path = tmp_path / "x.db"
    incident = Incident(
        "delivery",
        "UNKNOWN_ACK",
        "exactly_once",
        H,
        "test_unknown_ack",
    )
    case = learn_incident(str(path), incident)
    assert case.injection == "drop_ack_after_submission"
    assert summarize_assets(path).failure_antibodies == 1


def test_latency_campaign_emits_assets_and_daily_manifest(tmp_path):
    path = tmp_path / "x.db"
    marginal = LatencyMarginalValue(
        LatencyAxis.DECISION,
        50,
        100,
        0.01,
        1,
        0.1,
        Decimal("2"),
    )
    report = LatencyValueReport((), (marginal,))
    assert len(emit_latency_assets(path, report, campaign_id="c1")) == 1
    manifest = build_daily_manifest(
        path,
        market_date=date(2026, 12, 19),
        code_revision="abc",
        dataset_fingerprints=(H,),
        policy_fingerprint=H,
        now=datetime(2026, 12, 19, tzinfo=UTC),
    )
    assert len(manifest.manifest_hash) == 64
    assert summarize_assets(path).knowledge_assets == 1
