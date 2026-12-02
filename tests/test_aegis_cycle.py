from datetime import UTC, datetime
from pathlib import Path

import pytest

from scorpion.aegis_cycle import Source, review_cycle
from scorpion.aegis_hydra import Answer, answer_commitment
from scorpion.provenance import canonical_json


def test_review_cycle_rebuilds_inputs_and_withholds_on_validator_failure(tmp_path):
    import hashlib

    def put(name, data):
        path = tmp_path / name
        raw = canonical_json(data).encode()
        path.write_bytes(raw)
        return Source(path, hashlib.sha256(raw).hexdigest())

    t = "2026-11-23T00:00:00+00:00"
    end = "2026-11-23T01:00:00+00:00"
    reveal = "2026-11-23T02:00:00+00:00"
    now = datetime(2026, 11, 24, tzinfo=UTC)
    graph = put("graph", {
        "schema": "scorpion.axiom-graph.v1", "authority": "RESEARCH_ONLY",
        "nodes": [{"identity": "a"*64, "kind": "ASSUMPTION", "depends_on": [],
                   "evidence_sha256": "b"*64, "created": t,
                   "expires": "2026-12-01T00:00:00+00:00"}], "invalidations": [],
    })
    ghost = put("ghost", {"schema": "scorpion.ghost.v1", "authority": "RESEARCH_ONLY",
                         "capabilities": [{"name": "research", "dependencies": ["a"*64]}]})
    omega = put("omega", {
        "schema": "scorpion.omega.v1", "authority": "RESEARCH_ONLY", "budget": 5,
        "questions": [{"identity": "c"*64, "dependency": "a"*64, "endpoint": "adverse",
                       "sessions": 0, "adverse": 0, "ambiguous": 0, "observations": 20,
                       "threshold": 0.5, "cost_units": 5, "decision_relevance": 1}],
    })
    court = put("court", {
        "schema": "scorpion.calibration-court.v1", "authority": "RESEARCH_ONLY",
        "cases": [{"identity": "d"*64, "cutoff": t, "resolves": end}],
        "agents": ["null", "candidate"], "reference": "null", "alpha": 0.05,
        "forecasts": [], "outcomes": [],
    })
    answers = (Answer("e"*64, "1"*64, ()), Answer("f"*64, "2"*64, ("LEAK",)))
    hydra = put("hydra", {
        "schema": "scorpion.hydra.v1", "authority": "RESEARCH_ONLY",
        "challenges": [{"identity": a.identity, "family": "clock",
                        "commitment": answer_commitment(a)} for a in answers],
        "answers": answers, "submissions": [], "revisions": ["3"*64, "4"*64],
        "incumbent": "3"*64, "development_ids": [],
        "frozen": t, "deadline": end, "revealed": reveal,
    })
    inputs = dict(graph=graph, court=court, hydra=hydra, ghost=ghost, omega=omega,
                  as_of=now)
    result = review_cycle(**inputs)
    assert result.status == "REHEARSAL_FAILED" and result.proposed_research_units == 0
    assert "INCUMBENT_VALIDATOR_FAILURE" in result.blockers
    assert "INCOMPLETE_FORECAST_EVIDENCE" in result.blockers
    assert not result.authorizes_orders and not result.authorizes_compute_spend
    assert result == review_cycle(**inputs)
    with pytest.raises(ValueError, match="pin mismatch"):
        review_cycle(**(inputs | {"graph": Source(Path(graph.path), "0"*64)}))
