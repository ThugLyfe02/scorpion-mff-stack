from dataclasses import replace

from hypothesis import given, settings
from hypothesis import strategies as st

from scorpion.aegis_compression_lab import fixture, reference, shared_features


@given(st.integers(min_value=0, max_value=10000))
@settings(max_examples=30, deadline=None)
def test_shared_features_exact_decision_equivalence(index):
    work = fixture(index)
    assert reference(work) == shared_features(work)
    assert reference(replace(work, rows=tuple(reversed(work.rows)))) == shared_features(
        replace(work, rows=tuple(reversed(work.rows))),
    )


def test_shared_features_empty_and_missing():
    work = fixture(0)
    for rows in ((), (None,)*48):
        empty = replace(work, rows=rows)
        assert reference(empty) == shared_features(empty)
