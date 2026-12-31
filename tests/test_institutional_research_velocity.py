from dataclasses import asdict
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.institutional_benchmark import Case, Forecast, Outcome, evaluate
from scorpion.institutional_research_velocity import measure, receipt_bytes
from scorpion.provenance import stable_hash


def cohort(key: Any, start: int, offset: int, missing: bool = False) -> dict[str, Any]:
    cases = [Case(f"{offset+i:032x}", "TEST", f"{offset+i+100:032x}", "f"*64,
                  start+i*100, start+i*100+1, start+i*100+2, start+i*100+5)
             for i in range(5)]
    plan = {"schema": "scorpion.institutional-benchmark-plan.v1", "authority": "RESEARCH_ONLY",
            "campaign": f"{offset+200:032x}", "declared_freeze_ns": start-1,
            "embargo_ns": 10, "data_class": "SYNTHETIC", "target_definition_sha256": "f"*64,
            "baseline": "a"*64, "models": ["a"*64, "b"*64], "cases": [asdict(c) for c in cases]}
    forecasts = tuple(Forecast(c.identity, model, stable_hash(("feature", c.identity)),
                               c.decision_ns, p) for c in cases
                      for model, p in [("a"*64, 500_000), ("b"*64, 900_000)])
    outcomes = tuple(Outcome(c.identity, c.label_event_ns+1,
                             stable_hash(("outcome", c.identity)), 1)
                     for c in (cases[:-1] if missing else cases))
    as_of = start+500
    report = evaluate(plan, forecasts, outcomes, as_of_ns=as_of)
    receipt = {"schema": "scorpion.research-resource.v1",
               "benchmark_sha256": report["report_sha256"], "candidate": "b"*64,
               "started_ns": start-10, "finished_ns": start+450, "metered_at_ns": as_of,
               "metered_cpu_ns": 3600*10**9, "incremental_cost_microusd": 1_000_000}
    return {"plan": plan, "forecasts": [asdict(f) for f in forecasts],
            "outcomes": [asdict(o) for o in outcomes], "as_of_ns": as_of, "receipt": receipt,
            "signature": key.sign(receipt_bytes(receipt)).hex()}


def run(key: Any, cohorts: list[dict[str, Any]]) -> dict[str, Any]:
    return measure(cohorts, baseline="a"*64, candidate="b"*64, target_definition="f"*64,
                   meter_key=key.public_key().public_bytes_raw().hex(), as_of_ns=10000)


def test_recompute_exact_matched_gain() -> None:
    key = Ed25519PrivateKey.generate()
    report = run(key, [cohort(key, 1000, 1), cohort(key, 2000, 1000)])
    assert report["equal_cohort_brier_gain"] == {"numerator": 6, "denominator": 25}
    assert report["mean_gain_per_declared_usd"] == {"numerator": 3, "denominator": 25}
    assert report["authorizes_model_promotion"] is False


def test_incomplete_labels_abstain() -> None:
    key = Ed25519PrivateKey.generate()
    report = run(key, [cohort(key, 1000, 1, missing=True)])
    assert report["status"] == "ABSTAIN_INCOMPLETE"
    assert report["mean_gain_per_declared_usd"] is None


@pytest.mark.parametrize("fault", ["overlap", "reuse", "meter", "forecast"])
def test_fail_closed(fault: str) -> None:
    key = Ed25519PrivateKey.generate()
    a = cohort(key, 1000, 1)
    b = cohort(key, 2000 if fault != "overlap" else 1200, 1000)
    if fault == "reuse":
        b = a
    elif fault == "meter":
        b["receipt"]["incremental_cost_microusd"] = 1
    elif fault == "forecast":
        b["forecasts"][0]["probability_ppm"] = 999_999
    with pytest.raises(ValueError):
        run(key, [a, b])
