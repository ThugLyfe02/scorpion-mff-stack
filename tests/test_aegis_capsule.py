import hashlib
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.aegis_capsule import DOMAIN, review_capsules
from scorpion.provenance import canonical_json


def test_capsule_signed_failure_score_and_tampering(tmp_path):
    def put(name, obj):
        raw = canonical_json(obj).encode()
        path = tmp_path / name
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    def signed(key, role, payload):
        return {"payload": payload, "signature": key.sign(
            DOMAIN+role.encode()+b"\x00"+canonical_json(payload).encode(),
        ).hex()}

    keys = [Ed25519PrivateKey.generate() for _ in range(4)]
    public = [k.public_key().public_bytes_raw().hex() for k in keys]
    trust, tp = put("trust", {"schema": "scorpion.capsule-trust.v1",
                             "registrar": public[0], "resolver": public[1],
                             "agents": {"ref": public[2], "candidate": public[3]}})
    case = "a"*64
    plan, pp = put("plan", signed(keys[0], "register", {
        "schema": "scorpion.capsule-plan.v1", "authority": "RESEARCH_ONLY", "trust_sha256": tp,
        "registered": "2026-11-01T00:00:00Z", "reference": "ref", "alpha": 0.05,
        "cases": [{"identity": case, "cutoff": "2026-11-02T00:00:00Z",
                   "resolves": "2026-11-03T00:00:00Z", "failure_definition_sha256": "b"*64}],
    }))
    forecasts = [signed(key, "forecast", {
        "plan_sha256": pp, "agent": name, "case": case, "probability": probability,
        "issued": "2026-11-01T01:00:00Z", "obituary_sha256": "c"*64,
    }) for key, name, probability in ((keys[2], "ref", 0.5), (keys[3], "candidate", 0.9))]
    data = {"schema": "scorpion.capsule-evidence.v1", "plan_sha256": pp, "forecasts": forecasts,
            "outcomes": [signed(keys[1], "resolve", {
                "plan_sha256": pp, "case": case, "value": 1, "source_sha256": "d"*64,
                "available": "2026-11-03T01:00:00Z",
            })]}
    path, pin = put("evidence", data)
    now = datetime(2026, 11, 4, tzinfo=UTC)
    result = review_capsules(plan, pp, path, pin, trust, tp, as_of=now)
    assert result.court.scores[0].brier_mean_lower == pytest.approx(0.01)
    assert not result.independent_timestamp_verified
    forecasts[0]["payload"]["probability"] = 1
    path, pin = put("bad", data)
    with pytest.raises(ValueError, match="signature mismatch"):
        review_capsules(plan, pp, path, pin, trust, tp, as_of=now)
