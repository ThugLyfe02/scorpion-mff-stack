import hashlib

import pytest

from scorpion.aegis_ablation import PROTECTED
from scorpion.aegis_factorial import evaluate_factorial
from scorpion.provenance import canonical_json


def test_factorial_joint_interaction_and_missing_support(tmp_path):
    def put(name, data):
        path = tmp_path / name
        raw = canonical_json(data).encode()
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest()

    components = [{"name": n, "dependencies": [], "cpu_ns": 1,
                   "value_established": n in PROTECTED} for n in sorted(PROTECTED | {"a", "b"})]
    plan, pin = put("plan", {"schema": "scorpion.singularity-ablation.v1",
                            "authority": "RESEARCH_ONLY", "components": components,
                            "maximum_experiments": 10})
    case = "1"*64
    data = {"schema": "scorpion.factorial.v1", "authority": "RESEARCH_ONLY",
            "plan_sha256": pin, "components": ["a", "b"], "cases": [case],
            "rows": [{"case": case, "arm": arm, "loss": loss}
                     for arm, loss in (("FULL", 0.1), ("A", 0.1), ("B", 0.1), ("AB", 0.8))]}
    path, digest = put("observations", data)
    report = evaluate_factorial(plan, pin, path, digest)
    assert report.mean_interaction_loss == pytest.approx(0.7)
    assert not report.authorizes_removal
    data["cases"].append("2"*64)
    path, digest = put("partial", data)
    report = evaluate_factorial(plan, pin, path, digest)
    assert report.status == "INCOMPLETE"
    assert report.interaction_interval == pytest.approx((-0.65, 1.35))
    data["components"] = ["a", "risk"]
    path, digest = put("blocked", data)
    with pytest.raises(ValueError, match="protected or unplanned"):
        evaluate_factorial(plan, pin, path, digest)
