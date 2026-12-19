from datetime import UTC, datetime
from scorpion.compounding_assets import StrategyGenome, register_strategy, bury_strategy, record_knowledge_asset, register_failure_antibody, summarize_assets
from scorpion.research_portfolio import ResearchCandidate, rank_research_portfolio

H="a"*64
def test_assets_compound_and_dead_research_remains_memory(tmp_path):
    p=tmp_path/"s.db"; now=datetime(2026,12,19,tzinfo=UTC)
    register_strategy(p,StrategyGenome("s1","",H,H,(("trigger","gap"),)),now=now)
    register_strategy(p,StrategyGenome("s2","s1",H,H,(("trigger","gap"),("filter","regime"))),now=now)
    bury_strategy(p,strategy_id="s1",death_reason="failed OOS",falsification_hash=H,evidence_hash=H,now=now)
    record_knowledge_asset(p,asset_kind="NEGATIVE_RESULT",subject_id="s1",evidence_hash=H,payload={"why":"costs"},now=now)
    register_failure_antibody(p,failure_signature="duplicate-after-unknown-ack",invariant_name="exactly_once_intent",regression_test="test_unknown_ack",evidence_hash=H,now=now)
    s=summarize_assets(p)
    assert (s.strategies,s.dead_strategies,s.knowledge_assets,s.failure_antibodies)==(2,1,1,1)
    assert s.event_count==5 and s.head_event_hash!="0"*64

def test_research_portfolio_rewards_information_and_penalizes_authority():
    a=ResearchCandidate("safe",1,1,1,1,1,1,.1,0)
    b=ResearchCandidate("risky",1,1,1,1,1,1,.1,1)
    r=rank_research_portfolio((b,a))
    assert r[0].candidate_id=="safe"
    assert abs(sum(x.allocation_weight for x in r)-1)<1e-9
