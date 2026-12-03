from scorpion.aegis_compression_atlas import STRATA, workload
from scorpion.aegis_compression_lab import reference, shared_features
from scorpion.provenance import canonical_json


def test_atlas_all_strata_preserve_canonical_decisions():
    for stratum in STRATA:
        for i in (0, 1, 19, 99):
            work = workload(i, stratum)
            assert canonical_json(reference(work)) == canonical_json(shared_features(work))
