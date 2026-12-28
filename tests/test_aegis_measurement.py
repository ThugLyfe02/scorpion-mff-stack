import hashlib
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.aegis_marginal import MarginalReport, MarginalResource
from scorpion.aegis_measurement import DOMAIN, assess_complexity, verify_measurement
from scorpion.provenance import canonical_json


def test_complexity_keeps_memory_tradeoff_separate():
    report = MarginalReport("a"*64, "b"*64, "c"*64, 1500, (
        MarginalResource("DENSE", "ADAPTIVE", True, 50, 0.5, 10, 200, False,
                         "MEMORY_TRADEOFF"),
    ), "d"*64)
    tight = assess_complexity(report, maximum_extra_peak_bytes=100, minimum_cpu_saving=0.1)
    assert tight.rows[0].reasons == ("ALLOCATION_BUDGET_EXCEEDED",)
    assert not tight.authorizes_removal
    wide = assess_complexity(report, maximum_extra_peak_bytes=200, minimum_cpu_saving=0.1)
    assert wide.rows[0].state == "REVIEW_REQUIRED"


def test_measurement_receipt_signature_and_reconstruction(tmp_path, monkeypatch):
    def put(name, obj):
        path = tmp_path / name
        raw = canonical_json(obj).encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    key = Ed25519PrivateKey.generate()
    now = datetime(2026, 11, 25, tzinfo=UTC)
    trust, tp = put("trust", {
        "schema": "scorpion.measurement-trust.v1", "authority": "RESEARCH_ONLY",
        "witness": "test", "public_key": key.public_key().public_bytes_raw().hex(),
        "valid_from": "2026-11-24T00:00:00+00:00", "valid_until": "2026-11-26T00:00:00+00:00",
    })
    benchmark, bp = put("benchmark", {})
    rebuilt = MarginalReport(bp, "b"*64, "c"*64, 1500, (), "d"*64)
    monkeypatch.setattr("scorpion.aegis_measurement.review_marginal", lambda *_: rebuilt)
    payload = {
        "schema": "scorpion.measurement-receipt.v1", "authority": "RESEARCH_ONLY",
        "trust_sha256": tp, "witness": "test", "sequence": 1, "previous_sha256": "0"*64,
        "benchmark_sha256": bp, "reconstructed_sha256": rebuilt.report_sha256,
        "witnessed_at": now.isoformat(),
    }
    sig = key.sign(DOMAIN+canonical_json(payload).encode()).hex()
    receipt, rp = put("receipt", {"payload": payload, "signature": sig})
    args = dict(sequence=1, previous="0"*64, verify_at=now)
    result = verify_measurement(benchmark, bp, trust, tp, receipt, rp, **args)
    assert result.signature_verified and not result.physical_independence_verified
    payload["reconstructed_sha256"] = "e"*64
    receipt, rp = put("bad", {"payload": payload, "signature": sig})
    with pytest.raises(ValueError, match="signature mismatch"):
        verify_measurement(benchmark, bp, trust, tp, receipt, rp, **args)
