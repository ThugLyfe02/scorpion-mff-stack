import hashlib
from datetime import UTC, datetime

from scorpion.aegis_ghost import assess_continuity
from scorpion.provenance import canonical_json


def test_ghost_isolates_failed_dependencies(tmp_path):
    def put(name, value):
        path = tmp_path / name
        raw = canonical_json(value).encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    t = "2026-11-23T00:00:00+00:00"
    nodes = [{"identity": x*64, "kind": "ASSUMPTION", "depends_on": [],
              "evidence_sha256": "e"*64, "created": t,
              "expires": "2026-12-01T00:00:00+00:00"} for x in ("a", "b")]
    graph, gp = put("graph", {
        "schema": "scorpion.axiom-graph.v1", "authority": "RESEARCH_ONLY",
        "nodes": nodes, "invalidations": [
            {"node": "a"*64, "reason": "failed", "evidence_sha256": "f"*64,
             "observed_at": t},
        ],
    })
    manifest, mp = put("manifest", {
        "schema": "scorpion.ghost.v1", "authority": "RESEARCH_ONLY",
        "capabilities": [{"name": x, "dependencies": [x*64]} for x in ("a", "b", "c")],
    })
    report = assess_continuity(manifest, mp, graph, gp,
                               as_of=datetime(2026, 11, 24, tzinfo=UTC))
    assert tuple(v.status for v in report.capabilities) == (
        "SUSPENDED", "REVIEW_REQUIRED", "SUSPENDED",
    )
    assert not report.authorizes_orders and not report.authorizes_promotion
