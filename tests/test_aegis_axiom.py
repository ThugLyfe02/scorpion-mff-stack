from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.aegis_axiom import Invalidation, KnowledgeNode, assess_graph, diff_reports


def test_axiom_transitive_quarantine_and_historical_diff():
    t = datetime(2026, 11, 24, tzinfo=UTC)
    root = KnowledgeNode("a"*64, "ASSUMPTION", (), "e"*64, t, t+timedelta(days=4))
    model = KnowledgeNode("b"*64, "MODEL", (root.identity,), "f"*64,
                          t, t+timedelta(days=4))
    strategy = KnowledgeNode("c"*64, "STRATEGY", (model.identity,), "d"*64,
                             t, t+timedelta(days=4))
    independent = replace(root, identity="1"*64)
    nodes = (strategy, model, root, independent)
    invalidation = Invalidation(root.identity, "broken premise", "2"*64, t+timedelta(days=1))
    before = assess_graph(nodes, (invalidation,), as_of=t)
    after = assess_graph(nodes, (invalidation,), as_of=t+timedelta(days=2))
    assert all(n.state == "REVIEW_REQUIRED" for n in before.dispositions)
    assert len(diff_reports(before, after)) == 3
    assert sum(n.state == "QUARANTINED" for n in after.dispositions) == 3
    assert not after.authorizes_orders and not after.authorizes_promotion
    assert after == assess_graph(tuple(reversed(nodes)), (invalidation,),
                                 as_of=t+timedelta(days=2))
    with pytest.raises(ValueError, match="cycle"):
        assess_graph((replace(root, depends_on=(strategy.identity,)), model, strategy),
                     (), as_of=t)
    with pytest.raises(ValueError, match="unknown dependency"):
        assess_graph((strategy,), (), as_of=t)
