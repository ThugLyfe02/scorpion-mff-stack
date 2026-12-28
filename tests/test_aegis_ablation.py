import hashlib

from scorpion.aegis_ablation import PROTECTED, plan_ablations
from scorpion.provenance import canonical_json


def test_ablation_protects_transitive_dependencies_and_joint_candidates(tmp_path):
    rows = [{"name": n, "dependencies": ["shared"] if n == "risk" else [],
             "cpu_ns": 1, "value_established": True} for n in sorted(PROTECTED)]
    rows += [{"name": n, "dependencies": [], "cpu_ns": 100,
              "value_established": False} for n in ("shared", "a", "b")]
    raw = canonical_json({"schema": "scorpion.singularity-ablation.v1",
                          "authority": "RESEARCH_ONLY", "components": rows,
                          "maximum_experiments": 10}).encode()
    path = tmp_path / "components.json"
    path.write_bytes(raw)
    report = plan_ablations(path, hashlib.sha256(raw).hexdigest())
    assert any(v.removed == ("shared",) and v.status == "BLOCKED" for v in report.experiments)
    assert any(v.removed == ("a", "b") and v.status == "EXPERIMENT_PROPOSED"
               for v in report.experiments)
    assert not report.authorizes_removal
