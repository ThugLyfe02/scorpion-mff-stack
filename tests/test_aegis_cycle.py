import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.aegis_custody import DOMAIN, GENESIS, verify_cycle_custody
from scorpion.aegis_cycle import Source, review_cycle
from scorpion.aegis_darwin import assess_agents
from scorpion.aegis_firewall import review_firewall
from scorpion.aegis_hydra import Answer, answer_commitment
from scorpion.provenance import canonical_json


def test_review_cycle_rebuilds_inputs_and_withholds_on_validator_failure(tmp_path):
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
    assert result.institutional.passed and result.nemesis.passed
    assert result == review_cycle(**inputs)
    with pytest.raises(ValueError, match="pin mismatch"):
        review_cycle(**(inputs | {"graph": Source(Path(graph.path), "0"*64)}))

    # Retain independent witness key and signed exact input/report identity.
    key = Ed25519PrivateKey.generate()
    trust = put("trust", {
        "schema": "scorpion.aegis-cycle-trust.v1", "authority": "RESEARCH_ONLY",
        "witness_id": "independent", "public_key": key.public_key().public_bytes_raw().hex(),
        "valid_from": t, "valid_through": "2026-12-01T00:00:00+00:00",
    })
    payload = {
        "schema": "scorpion.aegis-cycle-receipt.v1", "authority": "RESEARCH_ONLY",
        "trust_sha256": trust.sha256, "witness_id": "independent", "sequence": 1,
        "previous_sha256": GENESIS, "as_of": now.isoformat(), "accepted_at": now.isoformat(),
        "inputs": {name: source.sha256 for name, source in (
            ("graph", graph), ("court", court), ("hydra", hydra),
            ("ghost", ghost), ("omega", omega),
        )},
        "cycle_sha256": result.report_sha256,
        "report_bytes_sha256": hashlib.sha256(canonical_json(result).encode()).hexdigest(),
    }
    signature = key.sign(DOMAIN+canonical_json(payload).encode()).hex()
    receipt = put("receipt", {"payload": payload, "signature": signature})
    params = dict(**inputs, trust=trust, receipt=receipt, expected_parent=GENESIS,
                  expected_sequence=1, verify_at=now)
    custody = verify_cycle_custody(**params)
    assert custody.signature_verified and custody.independently_rebuilt
    assert not custody.physical_custody_verified and not custody.authorizes_orders
    payload["cycle_sha256"] = "0"*64
    tampered = put("tampered", {"payload": payload, "signature": signature})
    with pytest.raises(ValueError, match="signature"):
        verify_cycle_custody(**(params | {"receipt": tampered}))
    with pytest.raises(ValueError, match="scope"):
        verify_cycle_custody(**(params | {"expected_parent": "1"*64}))

    accountability = assess_agents(court.path, court.sha256, hydra.path, hydra.sha256,
                                   as_of=now)
    assert len(accountability.plans) == 4
    assert all(p.disposition == "IMPROVEMENT_REVIEW" for p in accountability.plans)
    assert not accountability.authorizes_training and not accountability.authorizes_promotion

    policy = put("firewall", {
        "schema": "scorpion.intelligence-firewall.v1", "authority": "RESEARCH_ONLY",
        "candidate": "candidate", "validator_revision": "3"*64,
        "minimum_paired_gain": 0, "maximum_confident_error_fraction": 0.1,
        "minimum_cases": 1, "maximum_research_units": 5,
    })
    firewall = review_firewall(policy=policy.path, policy_pin=policy.sha256, **inputs)
    dimensions = {v.name: v.status for v in firewall.dimensions}
    assert firewall.status == "REJECTED"
    assert dimensions["VALIDATOR"] == "FAIL"
    assert dimensions["PREDICTION"] == "UNESTABLISHED"
    assert dimensions["ECONOMIC_RELEVANCE"] == "UNESTABLISHED"
    assert not firewall.authorizes_promotion and not firewall.authorizes_orders
