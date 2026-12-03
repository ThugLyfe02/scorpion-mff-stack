from dataclasses import replace
from datetime import UTC, datetime, timedelta

from scorpion.aegis_axiom import Invalidation, KnowledgeNode, assess_graph
from scorpion.aegis_omega import Question, allocate


def test_omega_blocks_invalidated_dependencies_and_irrelevant_questions():
    t = datetime(2026, 11, 24, tzinfo=UTC)
    node = KnowledgeNode("a"*64, "ASSUMPTION", (), "b"*64, t, t+timedelta(days=1))
    graph = assess_graph((node,), (), as_of=t)
    q = Question("c"*64, node.identity, "failure_rate", 0, 0, 0, 20, 0.5, 5, 1)
    irrelevant = replace(q, identity="d"*64, decision_relevance=0)
    report = allocate(graph, (q, irrelevant), budget=5)
    assert report.proposed_units <= 5
    assert report.allocations[1].reason == "NO_MODELED_DECISION_VALUE"
    assert not report.authorizes_compute_spend and not report.authorizes_orders
    revoked = assess_graph((node,), (Invalidation(node.identity, "failed", "e"*64, t),),
                           as_of=t)
    blocked = allocate(revoked, (q,), budget=5)
    assert blocked.proposed_units == 0
    assert blocked.allocations[0].reason == "DEPENDENCY_UNAVAILABLE"
