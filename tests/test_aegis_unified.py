import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from scorpion.aegis_unified import review_unified
from scorpion.provenance import canonical_json


def test_unified_refuses_cross_candidate_economic_evidence(tmp_path, monkeypatch):
    names = ("graph", "court", "hydra", "ghost", "omega", "firewall", "singularity",
             "measurements", "study", "root")
    payload = {"schema": "scorpion.unified-qualification.v1", "authority": "RESEARCH_ONLY",
               "candidate_artifact_sha256": "a"*64, "reference_artifact_sha256": "b"*64,
               "sources": {n: {"path": n, "sha256": "c"*64} for n in names}}
    raw = canonical_json(payload).encode()
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(raw)
    monkeypatch.setattr("scorpion.aegis_unified._root", lambda *_: None)
    registration = SimpleNamespace(kind="PAIRED_ECONOMIC_TRIAL", arms=(
        SimpleNamespace(artifact_hash="b"*64), SimpleNamespace(artifact_hash="d"*64),
    ))
    monkeypatch.setattr("scorpion.aegis_unified._study", lambda *_: registration)
    with pytest.raises(ValueError, match="economic artifact mismatch"):
        review_unified(manifest, hashlib.sha256(raw).hexdigest(), registry=tmp_path / "db",
                       inputs=tmp_path / "inputs", expected_chain="e"*64,
                       as_of=datetime(2026, 11, 30, tzinfo=UTC))
