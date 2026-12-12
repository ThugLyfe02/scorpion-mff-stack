import pytest

from scorpion.aegis_hyperion import tails


def test_tail_resolution_and_invalid_samples():
    small = tails(tuple(range(1000)))
    assert small.p99_us == 989
    assert small.p999_us is None
    large = tails(tuple(range(10000)))
    assert large.p999_us == 9989
    with pytest.raises(ValueError, match="invalid latency"):
        tails((-1,))
