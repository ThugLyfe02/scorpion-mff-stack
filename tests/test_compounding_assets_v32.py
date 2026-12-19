from datetime import UTC, datetime

from scorpion.compounding_assets import (
    StrategyGenome,
    bury_strategy,
    record_knowledge_asset,
    register_failure_antibody,
    register_strategy,
    summarize_assets,
)
from scorpion.research_portfolio import ResearchCandidate, rank_research_portfolio

H = "a" * 64


def test_assets_compound_and_dead_research_remains_memory(tmp_path):
    path = tmp_path / "s.db"
    now = datetime(2026, 12, 19, tzinfo=UTC)
    register_strategy(
        path,
        StrategyGenome("s1", "", H, H, (("trigger", "gap"),)),
        now=now,
    )
    register_strategy(
        path,
        StrategyGenome(
            "s2",
            "s1",
            H,
            H,
            (("trigger", "gap"), ("filter", "regime")),
        ),
        now=now,
    )
    bury_strategy(
        path,
        strategy_id="s1",
        death_reason="failed OOS",
        falsification_hash=H,
        evidence_hash=H,
        now=now,
    )
    record_knowledge_asset(
        path,
        asset_kind="NEGATIVE_RESULT",
        subject_id="s1",
        evidence_hash=H,
        payload={"why": "costs"},
        now=now,
    )
    register_failure_antibody(
        path,
        failure_signature="duplicate-after-unknown-ack",
        invariant_name="exactly_once_intent",
        regression_test="test_unknown_ack",
        evidence_hash=H,
        now=now,
    )
    summary = summarize_assets(path)
    assert (
        summary.strategies,
        summary.dead_strategies,
        summary.knowledge_assets,
        summary.failure_antibodies,
    ) == (2, 1, 1, 1)
    assert summary.event_count == 5
    assert summary.head_event_hash != "0" * 64


def test_research_portfolio_rewards_information_and_penalizes_authority():
    safe = ResearchCandidate("safe", 1, 1, 1, 1, 1, 1, 0.1, 0)
    risky = ResearchCandidate("risky", 1, 1, 1, 1, 1, 1, 0.1, 1)
    ranked = rank_research_portfolio((risky, safe))
    assert ranked[0].candidate_id == "safe"
    assert abs(sum(item.allocation_weight for item in ranked) - 1) < 1e-9
