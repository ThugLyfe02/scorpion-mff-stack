import hashlib
from datetime import UTC, datetime

import pytest

from scorpion.aegis_court import load_court
from scorpion.aegis_singularity import review_singularity
from scorpion.provenance import canonical_json


def test_singularity_refuses_incomplete_and_mismatched_measurements(tmp_path):
    def put(name, value):
        raw = canonical_json(value).encode()
        path = tmp_path / name
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    t = "2026-11-23T00:00:00+00:00"
    end = "2026-11-23T01:00:00+00:00"
    now = datetime(2026, 11, 24, tzinfo=UTC)
    cases = [{"identity": f"{i:064x}", "cutoff": t, "resolves": end} for i in range(100)]
    forecasts = [{"agent": a, "case": c["identity"], "probability": p, "issued": t}
                 for c in cases for a, p in (("full", 0.1), ("simple", 0.99))]
    outcomes = [{"case": c["identity"], "value": 1, "available": end} for c in cases]
    court, cp = put("court", {"schema": "scorpion.calibration-court.v1",
                            "authority": "RESEARCH_ONLY", "cases": cases,
                            "agents": ["full", "simple"], "reference": "full",
                            "alpha": 0.05, "forecasts": forecasts, "outcomes": outcomes})
    roster = load_court(court, cp, as_of=now).roster_sha256
    scope = {"host_sha256": "a"*64, "workload_sha256": "b"*64,
             "candidate_revision": "c"*64, "reference_revision": "d"*64}
    policy, pp = put("policy", {"schema": "scorpion.singularity.v1",
                              "authority": "RESEARCH_ONLY", "candidate": "simple",
                              "reference": "full", "court_roster_sha256": roster,
                              "removed_components": ["model"], "noninferiority_margin": 0.02,
                              "minimum_cases": 100, "maximum_p99_ns": 1000,
                              "minimum_cpu_saving_fraction": 0.2, **scope})
    rows = [{"case": c["identity"], "incumbent_ns": 900, "candidate_ns": 500,
             "incumbent_cpu_ns": 800, "candidate_cpu_ns": 400} for c in cases]
    data = {"schema": "scorpion.singularity-measurements.v1", "authority": "RESEARCH_ONLY",
            "policy_sha256": pp, "court_sha256": cp, "pairs": rows, **scope}
    measurements, mp = put("measurements", data)
    args = dict(policy=policy, policy_pin=pp, court=court, court_pin=cp, as_of=now)
    report = review_singularity(**args, measurements=measurements, measurements_pin=mp)
    assert report.cpu_saving_fraction == 0.5 and report.candidate_p99_ns == 500
    assert "NONINFERIORITY_UNESTABLISHED" in report.blockers
    assert "OVERLAPPING_OR_UNRESOLVED_CASES" in report.blockers
    assert report.status == "WITHHELD" and not report.authorizes_promotion
    data["pairs"] = rows[:-1]
    measurements, mp = put("partial", data)
    partial = review_singularity(**args, measurements=measurements, measurements_pin=mp)
    assert partial.cpu_saving_fraction is None
    assert "COMPLETE_MATCHED_ROSTER_REQUIRED" in partial.blockers
    data["host_sha256"] = "e"*64
    measurements, mp = put("wrong", data)
    with pytest.raises(ValueError, match="measurement scope"):
        review_singularity(**args, measurements=measurements, measurements_pin=mp)
