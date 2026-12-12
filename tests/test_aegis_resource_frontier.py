import hashlib

import pytest

from scorpion.aegis_compression_atlas import run_atlas
from scorpion.aegis_resource_frontier import review_frontier
from scorpion.provenance import canonical_json


def test_frontier_rebuilds_atlas_and_rejects_modified_roster(tmp_path):
    import json

    atlas = run_atlas()
    path = tmp_path / "atlas.json"
    raw = canonical_json(atlas).encode()
    path.write_bytes(raw)
    report = review_frontier(path, hashlib.sha256(raw).hexdigest())
    assert len(report.strata) == 5
    assert all(s.observations == 100 for s in report.strata)
    assert not report.authorizes_promotion
    modified = json.loads(raw)
    modified["pairs"][0]["candidate_sha256"] = "0"*64
    raw = canonical_json(modified).encode()
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="output reconstruction mismatch"):
        review_frontier(path, hashlib.sha256(raw).hexdigest())
