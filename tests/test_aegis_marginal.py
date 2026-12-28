import hashlib
import itertools
from pathlib import Path

import pytest

from scorpion import aegis_dispatch_lab
from scorpion.aegis_compression_atlas import STRATA, workload
from scorpion.aegis_dispatch_lab import MODES, Observation, Summary, dispatch
from scorpion.aegis_marginal import review_marginal
from scorpion.provenance import canonical_json, stable_hash


def test_marginal_reconstructs_and_detects_memory_tradeoff(tmp_path):
    implementation = stable_hash({
        name: hashlib.sha256(Path(aegis_dispatch_lab.__file__).with_name(name).read_bytes())
        .hexdigest()
        for name in ("aegis_arena.py", "aegis_compression_lab.py",
                     "aegis_compression_atlas.py", "aegis_dispatch_lab.py")
    })
    observations = []
    summaries = []
    orders = tuple(itertools.permutations(MODES))
    for name in STRATA:
        for i in range(100):
            work = workload(i+1001, name)
            for order, mode in enumerate(orders[i%6]):
                cpu, memory = (100, 100) if mode == "REFERENCE" else (50, 200)
                observations.append(Observation(name, stable_hash(work), mode, order,
                                                stable_hash(dispatch(work, mode)),
                                                cpu, cpu, memory))
        for mode in MODES:
            cpu, memory = (100, 100) if mode == "REFERENCE" else (50, 200)
            summaries.append(Summary(name, mode, 100, cpu*100, cpu, memory, True))
    report = aegis_dispatch_lab.DispatchReport(
        implementation, "a"*64, tuple(observations), tuple(summaries), True,
        stable_hash(("dispatch-lab-v1", (implementation, "a"*64,
                    tuple(observations), tuple(summaries), True))),
    )
    path = tmp_path / "dispatch.json"
    raw = canonical_json(report).encode()
    path.write_bytes(raw)
    result = review_marginal(path, hashlib.sha256(raw).hexdigest())
    assert result.observations == 1500
    assert result.resources[1].review_state == "MEMORY_TRADEOFF"
    assert result.resources[1].cpu_saving_fraction == 0.5
    assert not result.authorizes_orders and not result.certifies_economic_value
    bad = raw.replace(b'"all_equal":true', b'"all_equal":false', 1)
    path.write_bytes(bad)
    with pytest.raises(ValueError, match="summary mismatch"):
        review_marginal(path, hashlib.sha256(bad).hexdigest())
