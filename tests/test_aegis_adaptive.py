from dataclasses import replace

from scorpion.aegis_arena import prefer_shared_features
from scorpion.aegis_compression_atlas import STRATA, workload
from scorpion.aegis_compression_lab import reference, shared_features
from scorpion.provenance import canonical_json


def test_adaptive_selects_dense_not_negative_controls():
    for name in STRATA:
        work = workload(99, name)
        chosen = prefer_shared_features(work.arms, len(work.rows))
        assert chosen == (name in {"DENSE_REUSE", "MISSING_HEAVY"})
        output = shared_features(work) if chosen else reference(work)
        assert canonical_json(output) == canonical_json(reference(work))
    work = workload(1, "DENSE_REUSE")
    assert not prefer_shared_features(work.arms, 31)
    mixed = replace(work, arms=tuple(replace(a, kind="RANDOM") for a in work.arms))
    assert not prefer_shared_features(mixed.arms, len(mixed.rows))
