import hashlib
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.aegis_registration import DOMAIN, verify_registration
from scorpion.provenance import canonical_json


def test_registration_binds_plan_and_distinct_role_signatures(tmp_path):
    def put(name, value):
        path = tmp_path / name
        raw = canonical_json(value).encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    before = "2026-11-01T00:00:00+00:00"
    arms = [{"name": f"{kind}-{i}", "kind": kind, "lookback": 1, "seed": i,
             "threshold": 0, "ablation_of": None}
            for i, kind in enumerate(("CASH", "HOLD", "REFERENCE", "MOMENTUM",
                                      "REVERSION", "RANDOM", "RANDOM", "RANDOM"))]
    plan, pp = put("plan", {
        "schema": "scorpion.aegis-plan.v1", "authority": "RESEARCH_ONLY",
        "registered": before, "reference_revision": "a"*40, "sessions": ["2026-11-23"],
        "arms": arms, "alpha": 0.05, "clip_bps": 1000, "fee_bps": 2,
        "stress_multipliers": [1, 3], "minimum_sessions": 20,
        "minimum_regime_sessions": 3, "minimum_gain_bps": 0, "half_life_sessions": 20,
    })
    a, b = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    trust, tp = put("trust", {
        "schema": "scorpion.aegis-trust.v1", "authority": "RESEARCH_ONLY",
        "registered": before, "registrar_id": "registrar", "reviewer_id": "reviewer",
        "registrar_key": a.public_key().public_bytes_raw().hex(),
        "reviewer_key": b.public_key().public_bytes_raw().hex(),
    })
    payload = {"schema": "scorpion.aegis-registration.v1", "authority": "RESEARCH_ONLY",
               "plan_sha256": pp, "trust_sha256": tp, "family_id": "family",
               "registered": before}
    approval = {"payload": payload}
    for key, role in ((a, "registrar"), (b, "reviewer")):
        approval[role+"_signature"] = key.sign(
            DOMAIN+role.encode()+b"\x00"+canonical_json(payload).encode(),
        ).hex()
    path, ap = put("approval", approval)
    now = datetime(2026, 11, 25, tzinfo=UTC)
    receipt = verify_registration(plan, pp, trust, tp, path, ap, as_of=now)
    assert receipt.signatures_verified and not receipt.family_budget_reserved
    assert not receipt.authorizes_promotion and not receipt.timestamp_independently_verified
    payload["family_id"] = "other"
    path, ap = put("altered", approval)
    with pytest.raises(ValueError, match="signature"):
        verify_registration(plan, pp, trust, tp, path, ap, as_of=now)
