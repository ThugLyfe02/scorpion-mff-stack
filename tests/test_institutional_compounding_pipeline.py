from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.institutional_alpha_surveillance import assess
from scorpion.institutional_benchmark import Case, Forecast, Outcome
from scorpion.institutional_book import BookEvent
from scorpion.institutional_capture_research import _read_reviewed, atlas, twin
from scorpion.institutional_capture_spool import (
    POLICY,
    SEGMENT,
    drain,
    initialize,
    signing_bytes,
)
from scorpion.institutional_evidence_atlas import Window
from scorpion.institutional_execution_twin import Scenario
from scorpion.institutional_flow import Quote
from scorpion.institutional_twin_calibration import (
    CaptureSource,
    calibrate,
)
from scorpion.institutional_twin_calibration import signing_bytes as calibration_bytes
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash

S = 10**9
T = 1_700_000_000*S


def token(i: int) -> str:
    return f"{i:032x}"


def capture(tmp: Path, events: list[tuple[str, Any, int]]) -> CaptureSource:
    tmp.chmod(0o700)
    spool = tmp / "spool"
    spool.mkdir(mode=0o700)
    producer, reviewer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    policy = {"schema": POLICY, "authority": "NORMALIZED_RESEARCH_ONLY",
              "data_class": "SYNTHETIC", "dataset": "TEST", "stream": "V", "instrument": "XYZ",
              "producer_key": producer.public_key().public_bytes_raw().hex(),
              "reviewer_key": reviewer.public_key().public_bytes_raw().hex(),
              "entitlement_reference_sha256": "f"*64, "valid_from_ns": T-100,
              "valid_until_ns": T+100*S, "max_lag_ns": 100, "max_records": 16}
    path = tmp / "capture.db"
    pin = stable_hash(policy)
    initialize(path, policy, pin)
    head = GENESIS
    for seq, (kind, event, reviewed) in enumerate(events, 1):
        records = [{"source_id": stable_hash(("source", seq)), "kind": kind,
                    "data": asdict(event)}]
        segment = {"schema": SEGMENT, "policy_sha256": pin, "sequence": seq,
                   "parent": head, "created_ns": event.known_ns,
                   "first_record": seq, "records": records,
                   "normalized_sha256": stable_hash(records)}
        review = {"segment_sha256": stable_hash(segment), "reviewed_ns": reviewed,
                  "decision": "ADMIT_NORMALIZED_RESEARCH", "policy_sha256": pin}
        env = {"segment": segment, "review": review,
               "producer_signature": producer.sign(signing_bytes("producer", segment)).hex(),
               "reviewer_signature": reviewer.sign(signing_bytes("reviewer", review)).hex()}
        file = spool / f"segment-{seq:08d}.json"
        file.write_text(canonical_json(env))
        file.chmod(0o600)
        head = stable_hash(("scorpion.capture-link.v1", head, env))
    report = drain(path, spool, policy, pin, GENESIS, T+100*S, limit=64)
    assert report["head"] == head
    return CaptureSource(path, policy, pin, head)


def test_capture_review_cutoff_and_tamper(tmp_path: Path) -> None:
    source = capture(tmp_path, [("QUOTE", Quote("XYZ", T, T+1, 99, 101, 20, 20), T+30)])
    admission, _, quotes, _ = _read_reviewed(
        source.journal, source.policy, source.policy_pin, source.external_head, T+100*S)
    assert admission["records"] == 1
    assert quotes[0].known_ns == T+30
    result = atlas(source.journal, source.policy, source.policy_pin, source.external_head,
                   as_of_ns=T+100*S, windows=(Window(token(1), "XYZ", token(2), T+2, T+20),),
                   venue_map={"V": "LIT"}, quote_age_ns=100, report_delay_ns=100)
    assert result["atlas"]["windows"][0]["within_window_midpoint_change_bps"] is None
    with pytest.raises(ValueError, match="checkpoint"):
        _read_reviewed(source.journal, source.policy, source.policy_pin, GENESIS, T+100*S)


def book(seq: int, action: str, time: int, order: str = "", side: str = "",
         price: int = 0, quantity: int = 0) -> BookEvent:
    return BookEvent("V", "XYZ", seq, time, time+1, action, order, side, price, quantity)


def cases_source(tmp: Path) -> tuple[CaptureSource, list[Scenario]]:
    events = [book(1, "RESET", T), book(2, "ADD", T+2, "bid", "BID", 99, 20),
              book(3, "ADD", T+4, "ask", "ASK", 101, 20)]
    scenarios = [Scenario(token(i+1), "V", "XYZ", T+10+i*100, 10, 10,
                          "BUY", 5, 101, 1000, 0) for i in range(5)]
    return capture(tmp, [("BOOK", e, e.known_ns+1) for e in events]), scenarios


def signed(key: Ed25519PrivateKey, role: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"payload": payload, "signature": key.sign(calibration_bytes(role, payload)).hex()}


def calibration_fixture(tmp: Path) -> tuple[Any, ...]:
    source, scenarios = cases_source(tmp)
    supervisor, observer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    plan = {"schema": "scorpion.twin-calibration-plan.v1", "authority": "RESEARCH_ONLY",
            "campaign": token(999), "account_pin": "a"*64, "data_class": "SYNTHETIC",
            "frozen_ns": T, "cases": [{"scenario": asdict(s),
                "client_order_sha256": stable_hash(("client", s.identity)),
                "capture_policy_sha256": source.policy_pin, "mode": "AGGRESSIVE"}
                for s in scenarios]}
    obs = {"schema": "scorpion.twin-calibration-observation.v1", "authority": "RESEARCH_ONLY",
           "account_pin": "a"*64, "plan_sha256": stable_hash(plan), "data_class": "SYNTHETIC",
           "observed_ns": T+1000, "working_orders": 0, "positions": 0,
           "orders": [{"case": s.identity, "client_order_sha256": stable_hash(("client", s.identity)),
                       "broker_order_sha256": stable_hash(("broker", s.identity)),
                       "source_sha256": stable_hash(("obs", s.identity)),
                       "instrument": s.instrument, "side": s.side, "requested_quantity": 5,
                       "filled_quantity": 4, "average_price_nano": 101,
                       "submitted_ns": s.decision_ns+s.delay_ns,
                       "terminal_ns": s.decision_ns+s.delay_ns+s.wait_ns, "status": "CANCELED"}
                      for s in scenarios]}
    return source, supervisor, observer, plan, obs


def run_calibration(source: CaptureSource, supervisor: Ed25519PrivateKey,
                    observer: Ed25519PrivateKey, plan: dict[str, Any],
                    obs: dict[str, Any]) -> dict[str, Any]:
    return calibrate(signed(supervisor, "supervisor", plan), signed(observer, "observer", obs),
                     plan_pin=stable_hash(plan),
                     supervisor_key=supervisor.public_key().public_bytes_raw().hex(),
                     observer_key=observer.public_key().public_bytes_raw().hex(),
                     account_pin="a"*64, captures={source.policy_pin: source}, as_of_ns=T+100*S)


def test_bound_twin_and_matched_calibration(tmp_path: Path) -> None:
    source, supervisor, observer, plan, obs = calibration_fixture(tmp_path)
    scenario = Scenario(**plan["cases"][0]["scenario"])
    result = twin(source.journal, source.policy, source.policy_pin, source.external_head,
                  scenario=scenario, as_of_ns=T+100*S)
    assert result["result"]["aggressive"]["displayed_quantity"] == 5
    report = run_calibration(source, supervisor, observer, plan, obs)
    assert report["comparable"] == 5 and not report["blockers"]
    assert report["mean_point_signed_error"] == {"numerator": -1, "denominator": 5}
    assert report["authorizes_orders"] is False


@pytest.mark.parametrize("fault", ["missing", "rejected", "position", "wrong_mode"])
def test_calibration_abstains(tmp_path: Path, fault: str) -> None:
    source, supervisor, observer, plan, obs = calibration_fixture(tmp_path)
    if fault == "missing":
        obs["orders"].pop()
    elif fault == "rejected":
        obs["orders"][0].update(status="REJECTED", filled_quantity=0, average_price_nano=None)
    elif fault == "position":
        obs["positions"] = 1
    else:
        plan["cases"][0]["mode"] = "PASSIVE"
        obs["plan_sha256"] = stable_hash(plan)
    report = run_calibration(source, supervisor, observer, plan, obs)
    assert report["blockers"] and report["mean_sensitivity_distance"] is None


@pytest.mark.parametrize("fault", ["broker_reuse", "client_mismatch", "price", "late", "account"])
def test_calibration_rejects_contamination(tmp_path: Path, fault: str) -> None:
    source, supervisor, observer, plan, obs = calibration_fixture(tmp_path)
    if fault == "broker_reuse":
        obs["orders"][1]["broker_order_sha256"] = obs["orders"][0]["broker_order_sha256"]
    elif fault == "client_mismatch":
        obs["orders"][0]["client_order_sha256"] = "c"*64
    elif fault == "price":
        obs["orders"][0]["average_price_nano"] = 102
    elif fault == "late":
        obs["orders"][0]["submitted_ns"] += 1
    else:
        obs["account_pin"] = "b"*64
    with pytest.raises(ValueError):
        run_calibration(source, supervisor, observer, plan, obs)


def cohort(index: int, probability: int) -> dict[str, Any]:
    start = T+1000+index*10000
    cases = [Case(token(index*100+i+1), "XYZ", token(index*100+i+10000), "f"*64,
                  start+i*100, start+i*100+1, start+i*100+2, start+i*100+5)
             for i in range(5)]
    plan = {"schema": "scorpion.institutional-benchmark-plan.v1", "authority": "RESEARCH_ONLY",
            "campaign": token(index+100000), "declared_freeze_ns": T, "embargo_ns": 10,
            "data_class": "SYNTHETIC", "target_definition_sha256": "f"*64, "baseline": "a"*64,
            "models": ["a"*64, "b"*64], "cases": [asdict(c) for c in cases]}
    forecasts = [asdict(Forecast(c.identity, model, stable_hash(("feature", c.identity)),
                                 c.decision_ns, p)) for c in cases
                 for model, p in [("a"*64, 500_000), ("b"*64, probability)]]
    outcomes = [asdict(Outcome(c.identity, c.label_event_ns+1,
                               stable_hash(("outcome", c.identity)), 1)) for c in cases]
    return {"plan": plan, "forecasts": forecasts, "outcomes": outcomes, "as_of_ns": start+500}


def surveillance_fixture() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cohorts = [cohort(i, p) for i, p in enumerate([900000, 900000, 100000, 100000, 900000])]
    policy = {"schema": "scorpion.alpha-surveillance-policy.v1", "authority": "RESEARCH_ONLY",
              "data_class": "SYNTHETIC", "baseline": "a"*64, "candidate": "b"*64,
              "target_definition_sha256": "f"*64, "declared_freeze_ns": T,
              "reference_count": 2, "plan_sha256s": [stable_hash(c["plan"]) for c in cohorts],
              "max_brier_increase_ppm": 100000, "max_gain_decline_ppm": 100000,
              "minimum_coverage_ppm": 800000, "min_consecutive_degraded": 2}
    return policy, cohorts


def test_surveillance_latched_despite_recovery() -> None:
    policy, cohorts = surveillance_fixture()
    report = assess(policy, cohorts, pin=stable_hash(policy), as_of_ns=T+100*S)
    assert report["alarm_latched"] is True
    assert report["status"] == "DEGRADATION_REVIEW_REQUIRED"
    assert not report["rows"][-1]["flags"]


def test_surveillance_incomplete_cannot_clear() -> None:
    policy, cohorts = surveillance_fixture()
    assert assess(policy, cohorts[:2], pin=stable_hash(policy),
                  as_of_ns=T+100*S)["status"] == "ABSTAIN_INCOMPLETE"
    cohorts[1]["outcomes"].pop()
    assert assess(policy, cohorts, pin=stable_hash(policy),
                  as_of_ns=T+100*S)["reference_brier"] is None


def test_surveillance_reordered_or_reused_sources_denied() -> None:
    policy, cohorts = surveillance_fixture()
    with pytest.raises(ValueError, match="plan mismatch"):
        assess(policy, list(reversed(cohorts)), pin=stable_hash(policy), as_of_ns=T+100*S)
    cohorts[2]["outcomes"][0]["source_sha256"] = cohorts[0]["outcomes"][0]["source_sha256"]
    with pytest.raises(ValueError, match="source reuse"):
        assess(policy, cohorts, pin=stable_hash(policy), as_of_ns=T+100*S)


def test_capture_atlas_durable_archive_and_cli(tmp_path: Path) -> None:
    import hashlib

    from scorpion.institutional_asset_journal import export, initialize, verify
    from scorpion.institutional_compounding_cli import execute

    source = capture(tmp_path, [("QUOTE", Quote("XYZ", T, T+1, 99, 101, 20, 20), T+2)])
    journal = tmp_path / "atlas.db"
    initialize(journal)
    manifest = {"schema": "scorpion.capture-atlas-input.v1", "authority": "RESEARCH_ONLY",
                "capture": {"journal": str(source.journal), "policy": source.policy,
                            "policy_pin": source.policy_pin, "external_head": source.external_head},
                "windows": [asdict(Window(token(1), "XYZ", token(2), T+3, T+20))],
                "venue_map": {"V": "LIT"}, "quote_age_ns": 100, "report_delay_ns": 100}
    result = execute(manifest, T+100*S)
    from scorpion.institutional_asset_journal import append

    head = append(journal, GENESIS, result)
    assert verify(journal, head)["dna_windows"] == 1
    assert export(journal, head, 1) == result
    with pytest.raises(ValueError, match="already reserved"):
        append(journal, head, result)
    assert hashlib.sha256(canonical_json(manifest).encode()).hexdigest()


def test_capture_health_detects_conflict_and_staleness(tmp_path: Path) -> None:
    from scorpion.institutional_capture_health import inspect

    source = capture(tmp_path, [
        ("QUOTE", Quote("XYZ", T, T+1, 99, 101, 20, 20), T+2),
        ("QUOTE", Quote("XYZ", T, T+3, 98, 101, 20, 20), T+4)])
    policy = {"schema": "scorpion.capture-health-policy.v1", "authority": "RESEARCH_ONLY",
              "capture_policy_sha256": source.policy_pin, "max_review_age_ns": 100,
              "max_knowledge_age_ns": 100, "max_effective_delay_ns": 2,
              "minimum_quote_count": 3, "max_capacity_ppm": 900000}
    report = inspect(source.journal, source.policy, source.policy_pin, source.external_head,
                     health_policy=policy, health_pin=stable_hash(policy), as_of_ns=T+1000)
    assert set(report["flags"]) == {"CONFLICTING_SAME_EVENT_QUOTES", "REVIEW_STALE_OR_ABSENT",
                                     "CAPTURE_STALE_OR_ABSENT", "REVIEWED_AVAILABILITY_DELAY",
                                     "QUOTE_COVERAGE_INSUFFICIENT"}
    assert report["manipulation_verified"] is False
