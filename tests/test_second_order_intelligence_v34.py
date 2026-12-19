from datetime import UTC, datetime, timedelta

from scorpion.causal_strategy_graph import (
    StrategyExposure,
    build_dependency_graph,
)
from scorpion.contradiction_engine import (
    BeliefClaim,
    ContradictionState,
    detect_contradiction,
)
from scorpion.epistemic_trust import (
    EvidenceTrustInput,
    freshness_score,
    score_epistemic_trust,
)
from scorpion.evidence_decay import (
    RevalidationReason,
    evaluate_evidence_validity,
)
from scorpion.research_meta_learning import (
    ResearchMethodOutcome,
    rank_research_methods,
)

H = "a" * 64


def test_epistemic_trust_penalizes_contradiction_and_age():
    now = datetime(2026, 12, 19, tzinfo=UTC)
    fresh = freshness_score(now, now=now)
    old = freshness_score(now - timedelta(days=60), now=now)
    assert fresh > old
    trusted = score_epistemic_trust(
        EvidenceTrustInput("e", 1, 1, 1, fresh, 0, 1)
    )
    contradicted = score_epistemic_trust(
        EvidenceTrustInput("e2", 1, 1, 1, fresh, 1, 1)
    )
    assert trusted.score > contradicted.score


def test_evidence_revalidates_on_regime_change():
    now = datetime(2026, 12, 19, tzinfo=UTC)
    result = evaluate_evidence_validity(
        evidence_id="e",
        observed_ts_utc=now - timedelta(days=1),
        current_regime="HIGH_VOL",
        evidence_regime="LOW_VOL",
        policy_fingerprint=H,
        evidence_policy_fingerprint=H,
        contradicted=False,
        now=now,
    )
    assert not result.valid
    assert result.reason is RevalidationReason.REGIME_CHANGE


def test_shared_failure_mode_creates_hidden_cluster_risk():
    left = StrategyExposure(
        "a",
        frozenset({"momentum"}),
        frozenset({"risk_on"}),
        frozenset({"liquid"}),
        frozenset({"vol_spike", "gap"}),
    )
    right = StrategyExposure(
        "b",
        frozenset({"momentum"}),
        frozenset({"risk_on"}),
        frozenset({"liquid"}),
        frozenset({"vol_spike", "gap"}),
    )
    assert build_dependency_graph((left, right))[0].hidden_cluster_risk


def test_meta_learning_prefers_replicated_efficient_method():
    strong = ResearchMethodOutcome("strong", 10, 4, 3, 10, 8, 0.05)
    weak = ResearchMethodOutcome("weak", 10, 0, 1, 20, 2, 0.4)
    assert rank_research_methods((weak, strong))[0].method_id == "strong"


def test_contradiction_commissions_discriminating_experiments():
    left = BeliefClaim("a", 1, H, "R1", H, 0.9)
    right = BeliefClaim("b", -1, H, "R1", "b" * 64, 0.8)
    contradiction = detect_contradiction(left, right)
    assert contradiction is not None
    assert contradiction.state is ContradictionState.REQUIRES_EXPERIMENT
    assert "alternate_dataset_replication" in contradiction.discriminating_experiments
