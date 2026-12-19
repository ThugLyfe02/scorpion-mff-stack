from datetime import UTC, date, datetime
from decimal import Decimal
from scorpion.compounding_assets import StrategyGenome, register_strategy, bury_strategy, summarize_assets
from scorpion.strategy_topology import cemetery_collision
from scorpion.replication_gate import ReplicationResult, evaluate_replication
from scorpion.failure_learning import Incident, learn_incident
from scorpion.daily_manifest import build_daily_manifest
from scorpion.latency_value import LatencyAxis, LatencyMarginalValue, LatencyValueReport
from scorpion.asset_emission import emit_latency_assets

H="a"*64
def test_cemetery_blocks_equivalent_research(tmp_path):
    p=tmp_path/"x.db"; now=datetime(2026,12,19,tzinfo=UTC)
    register_strategy(p,StrategyGenome("dead","",H,H,(("trigger","gap"),("exit","close"))),now=now)
    bury_strategy(p,strategy_id="dead",death_reason="costs",falsification_hash=H,evidence_hash=H,now=now)
    register_strategy(p,StrategyGenome("candidate","",H,H,(("trigger","gap"),("exit","close"))),now=now)
    assert cemetery_collision(p,"candidate")[0].economically_equivalent

def test_replication_requires_independent_implementation():
    a=ReplicationResult("e","i1","d1",.10,1); b=ReplicationResult("e","i2","d2",.11,1)
    assert evaluate_replication((a,b)).passed
    assert not evaluate_replication((a,ReplicationResult("e","i1","d2",.11,1))).passed

def test_incident_becomes_antibody_and_chaos_case(tmp_path):
    p=tmp_path/"x.db"; c=learn_incident(str(p),Incident("delivery","UNKNOWN_ACK","exactly_once",H,"test_unknown_ack"))
    assert c.injection=="drop_ack_after_submission"
    assert summarize_assets(p).failure_antibodies==1

def test_latency_campaign_emits_assets_and_daily_manifest(tmp_path):
    p=tmp_path/"x.db"
    report=LatencyValueReport((),(LatencyMarginalValue(LatencyAxis.DECISION,50,100,.01,1,.1,Decimal("2")),))
    assert len(emit_latency_assets(p,report,campaign_id="c1"))==1
    m=build_daily_manifest(p,market_date=date(2026,12,19),code_revision="abc",dataset_fingerprints=(H,),policy_fingerprint=H,now=datetime(2026,12,19,tzinfo=UTC))
    assert len(m.manifest_hash)==64 and summarize_assets(p).knowledge_assets==1
