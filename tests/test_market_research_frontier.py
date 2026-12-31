import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_market_intelligence_assets import AS_OF, NOW, START, fixture, report, token

from scorpion import market_frontier_registry as registry
from scorpion import market_tenant_gateway as gateway
from scorpion.market_asset_license import signing_bytes as license_bytes
from scorpion.market_research_frontier import analyze_frontier, verify_frontier
from scorpion.provenance import stable_hash


def inputs(offset: int = 0) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    plan, tape = fixture(offset)
    rows = []
    for s in plan["studies"]:
        role = "FIT" if s["known_ms"] < plan["split_ms"] else "HOLDOUT"
        rows.append({"study": s["identity"], "role": role,
                     "source_event_sha256": stable_hash(("event", s["identity"])),
                     "source_record_sha256": stable_hash(("record", s["identity"])),
                     "leakage_group": s["identity"], "feature_start_ms": s["known_ms"]-1,
                     "label_available_ms": s["exit_ms"], "disposition": "MISSED",
                     "declared_delay_ms": 0, "research_cost_units": 2})
    return plan, tape, {"schema": "scorpion.research-frontier-plan.v1",
                        "authority": "RESEARCH_ONLY", "plan_sha256": stable_hash(plan),
                        "tape_sha256": stable_hash(tape), "registered_ms": START+56_000,
                        "fit_cutoff_ms": START+56_000, "embargo_ms": 1000, "rows": rows}


def analyze(plan: dict[str, Any], tape: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    gate = {**gate, "plan_sha256": stable_hash(plan), "tape_sha256": stable_hash(tape)}
    return analyze_frontier(plan, tape, gate, plan_pin=stable_hash(plan),
                            tape_pin=stable_hash(tape), gate_pin=stable_hash(gate), as_of=AS_OF)


def test_frontier_measured_stress_and_opportunity() -> None:
    r = analyze(*inputs())
    verify_frontier(r)
    assert r["fit_count"] == r["holdout_count"] == 10
    assert all(row["delays"]["0"] == 100 for row in r["holdout_rows"])
    assert all(row["stress"]["SEVERE"] < 0 for row in r["holdout_rows"])
    assert all(row["findings"]["SEVERE_STRESS_NONPOSITIVE"] == 5 for row in r["failure_atlas"])
    assert all(row["first_measured_half_crossing_ms"] == 1000 for row in r["half_life"])
    missed = next(row for row in r["opportunity_cost"] if row["disposition"] == "MISSED")
    assert missed["mean_bps"] == {"numerator": 100, "denominator": 1}
    assert r["source_authenticity_verified"] is r["authorizes_orders"] is False


@pytest.mark.parametrize("mode", ["event", "record", "role", "embargo", "feature", "label", "delay"])
def test_admission_failures(mode: str) -> None:
    plan, tape, gate = inputs()
    rows = gate["rows"]
    if mode in ("event", "record"):
        field = f"source_{mode}_sha256"
        rows[1][field] = rows[0][field]
    elif mode == "role":
        rows[10]["role"] = "FIT"
    elif mode == "embargo":
        gate["embargo_ms"] = 10_000
    elif mode == "feature":
        rows[0]["feature_start_ms"] += 1
    elif mode == "label":
        rows[0]["label_available_ms"] = AS_OF+1
    else:
        rows[10]["declared_delay_ms"] = 1
    with pytest.raises(ValueError):
        analyze(plan, tape, gate)


def test_missing_and_group_suppression_priority() -> None:
    plan, tape, gate = inputs()
    # Remove the severe delay quote for a single equity holdout.
    tape["quotes"] = [q for q in tape["quotes"] if not (
        q["instrument"] == plan["studies"][10]["instrument"]
        and q["event_ms"] == START+65_000)]
    result = analyze(plan, tape, gate)
    assert result["research_priority"][0]["unknown_severe"] == 1
    assert result["research_priority"][0]["market"] == "EQUITY"
    equity = next(r for r in result["half_life"] if r["market"] == "EQUITY")
    assert equity["status"] == "INSUFFICIENT_OR_INCOMPLETE"
    for row in gate["rows"]:
        row["leakage_group"] = token(1)
    result = analyze(plan, tape, gate)
    assert all(r["scenarios"]["BASELINE"]["mean_bps"] is None for r in result["adversarial_stress"])


def test_registry_stale_reuse_and_group_overlap() -> None:
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"registry.db"
        registry.initialize(path)
        first = analyze(*inputs())
        head = registry.append(path, first, registry.GENESIS)
        assert registry.verify(path, head)["claims"] == 20
        with pytest.raises(ValueError):
            registry.append(path, first, head)
        with pytest.raises(ValueError):
            registry.verify(path, registry.GENESIS)
        plan, tape, gate = inputs(1000)
        gate["rows"][0]["leakage_group"] = first["admission_claims"][0]["leakage_group"]
        with pytest.raises(ValueError):
            registry.append(path, analyze(plan, tape, gate), head)
        second = analyze(*inputs(1000))
        head2 = registry.append(path, second, head)
        assert registry.verify(path, head2)["campaigns"] == 2
        with sqlite3.connect(path) as db:
            db.execute("UPDATE batches SET head=? WHERE seq=1", ("f"*64,))
        with pytest.raises(ValueError):
            registry.verify(path, head2)


def test_registry_concurrent_expected_head() -> None:
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"registry.db"
        registry.initialize(path)

        def try_append(offset: int) -> str:
            try:
                return registry.append(path, analyze(*inputs(offset)), registry.GENESIS)
            except ValueError:
                return "refused"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(try_append, (0, 1000)))
        assert outcomes.count("refused") == 1
        assert registry.verify(path, next(x for x in outcomes if x != "refused"))["campaigns"] == 1


def signed(key: Ed25519PrivateKey, payload: dict[str, Any], *, request: bool) -> dict[str, Any]:
    message = gateway.signing_bytes(payload) if request else license_bytes(payload)
    return {"payload": payload, "signature": key.sign(message).hex()}


def tenant_inputs() -> tuple[Any, ...]:
    issuer, client, other = (Ed25519PrivateKey.generate() for _ in range(3))
    r = report()
    p2, t2 = fixture(1000)
    r2 = report(p2, t2)
    policy = {"schema": "scorpion.tenant-policy.v1", "authority": "AGGREGATE_REVIEW_ONLY",
              "licensing_key": issuer.public_key().public_bytes_raw().hex(),
              "tenants": [{"tenant": token(i),
                           "request_key": key.public_key().public_bytes_raw().hex(),
                           "report_sha256": rep["report_sha256"], "products": ["CAPACITY_COVERAGE"],
                           "quota": 2, "revoked": False}
                          for i, key, rep in ((1, client, r), (2, other, r2))]}
    permit = signed(issuer, {"schema": "scorpion.market-analytics-license.v1",
                            "authority": "AGGREGATE_REVIEW_ONLY", "audience": token(1),
                            "report_sha256": r["report_sha256"], "products": ["CAPACITY_COVERAGE"],
                            "issued_at": NOW.isoformat().replace("+00:00", "Z"),
                            "expires_at": (NOW+timedelta(hours=1)).isoformat()
                            .replace("+00:00", "Z")},
                    request=False)
    payload = {"schema": "scorpion.tenant-request.v1", "authority": "AGGREGATE_REVIEW_ONLY",
               "tenant": token(1), "nonce": token(11), "report_sha256": r["report_sha256"],
               "product": "CAPACITY_COVERAGE", "license_sha256": stable_hash(permit),
               "issued_at": NOW.isoformat().replace("+00:00", "Z"),
               "expires_at": (NOW+timedelta(minutes=2)).isoformat().replace("+00:00", "Z")}
    return policy, r, r2, client, other, permit, payload


def test_tenant_signature_replay_quota_and_isolation() -> None:
    policy, r, r2, client, other, permit, payload = tenant_inputs()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"tenant.db"
        gateway.initialize(path, policy)
        req = signed(client, payload, request=True)
        for wrong_report, wrong_request in ((r2, req), (r, signed(other, payload, request=True))):
            with pytest.raises(ValueError):
                gateway.authorize(path, policy, wrong_report, permit, wrong_request, as_of=NOW)
        output = gateway.authorize(path, policy, r, permit, req, as_of=NOW)
        assert output["product"] == "CAPACITY_COVERAGE"
        assert "tenant" not in output and "report_sha256" not in output
        assert output["authorizes_orders"] is False
        with pytest.raises(ValueError):
            gateway.authorize(path, policy, r, permit, req, as_of=NOW)
        req2 = signed(client, {**payload, "nonce": token(12)}, request=True)
        gateway.authorize(path, policy, r, permit, req2, as_of=NOW)
        req3 = signed(client, {**payload, "nonce": token(13)}, request=True)
        with pytest.raises(ValueError):
            gateway.authorize(path, policy, r, permit, req3, as_of=NOW)


def test_tenant_revocation_and_concurrent_replay() -> None:
    policy, r, _, client, _, permit, payload = tenant_inputs()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"tenant.db"
        gateway.initialize(path, policy)
        req = signed(client, payload, request=True)

        def attempt(_: int) -> bool:
            try:
                gateway.authorize(path, policy, r, permit, req, as_of=NOW)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(attempt, (0, 1))) == [False, True]
        narrowed = deepcopy(policy)
        narrowed["tenants"][0]["revoked"] = True
        gateway.activate(path, policy, narrowed)
        with pytest.raises(ValueError):
            gateway.activate(path, narrowed, policy)
        for selected in (policy, narrowed):
            req2 = signed(client, {**payload, "nonce": token(12)}, request=True)
            with pytest.raises(ValueError):
                gateway.authorize(path, selected, r, permit, req2, as_of=NOW)
