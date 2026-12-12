import pytest

from scorpion.aegis_compression_atlas import STRATA, workload
from scorpion.aegis_dispatch_lab import MODES, dispatch


def test_dispatch_modes_preserve_outputs_on_all_strata():
    for name in STRATA:
        work = workload(1001, name)
        expected = dispatch(work, "REFERENCE")
        for mode in MODES:
            assert dispatch(work, mode) == expected
    with pytest.raises(ValueError, match="unknown dispatch"):
        dispatch(workload(1001, "DENSE_REUSE"), "UNAPPROVED")
