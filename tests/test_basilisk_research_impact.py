import pytest

from scorpion.basilisk_compound import Artifact
from scorpion.basilisk_research_impact import computation_key, measure_impact


def test_shared_descendant_counted_once() -> None:
    graph = (
        Artifact("root"), Artifact("a", ("root",)), Artifact("b", ("root",)),
        Artifact("c", ("a", "b")), Artifact("unrelated"),
    )
    result = measure_impact(graph, ("root",), {a.identity: 1 for a in graph})
    assert result[0].affected == ("a", "b", "c", "root")
    assert result[0].downstream_value == 3


def test_value_roster_rejected() -> None:
    with pytest.raises(ValueError):
        measure_impact((Artifact("root"),), ("root",), {})


def test_computation_identity() -> None:
    kwargs = dict(implementation="a"*64, dataset="b"*64, parameters="c"*64,
                  environment="d"*64)
    a = computation_key(**kwargs, upstream=("e"*64, "f"*64))
    assert a == computation_key(**kwargs, upstream=("e"*64, "f"*64))
    assert a != computation_key(**kwargs, upstream=("f"*64, "e"*64))
    assert a != computation_key(**(kwargs | {"dataset": "0"*64}), upstream=("e"*64, "f"*64))


def test_invalid_digest() -> None:
    with pytest.raises(ValueError):
        computation_key(implementation="x", dataset="b"*64, parameters="c"*64,
                        environment="d"*64, upstream=())
