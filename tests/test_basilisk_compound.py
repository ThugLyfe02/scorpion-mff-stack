import pytest

from scorpion.basilisk_compound import Artifact, Opportunity, allocate, invalidation_closure


def test_dependency_invalidation() -> None:
    graph = (
        Artifact("data"),
        Artifact("feature", ("data",)),
        Artifact("strategy", ("feature",)),
        Artifact("independent"),
    )
    assert invalidation_closure(graph, frozenset({"data"})) == (
        "data", "feature", "strategy",
    )
    assert invalidation_closure(graph, frozenset()) == ()


@pytest.mark.parametrize("graph", [
    (Artifact("a", ("a",)),),
    (Artifact("a", ("b",)), Artifact("b", ("a",))),
    (Artifact("a", ("missing",)),),
    (Artifact("a"), Artifact("a")),
    (Artifact("a"), Artifact("b", ("a", "a"))),
])
def test_invalid_graph(graph: tuple[Artifact, ...]) -> None:
    with pytest.raises(ValueError):
        invalidation_closure(graph, frozenset())


def test_unknown_root() -> None:
    with pytest.raises(ValueError):
        invalidation_closure((Artifact("a"),), frozenset({"missing"}))


def test_allocation_budget_and_reuse() -> None:
    items = (
        Opportunity("a", "same", 10, 2),
        Opportunity("b", "same", 9, 2),
        Opportunity("c", "other", 4, 2),
        Opportunity("d", "prior", 100, 1),
    )
    assert allocate(items, 4, frozenset({"prior"})) == ("a", "c")
    assert allocate(tuple(reversed(items)), 4, frozenset({"prior"})) == ("a", "c")
    assert allocate(items, 0) == ()


@pytest.mark.parametrize("cost", [0, -1, 10**12 + 1])
def test_invalid_cost(cost: int) -> None:
    with pytest.raises(ValueError):
        allocate((Opportunity("a", "a", 1, cost),), 10)


def test_tie_break_and_duplicate_identity() -> None:
    items = (Opportunity("b", "b", 2, 2), Opportunity("a", "a", 1, 1))
    assert allocate(items, 1) == ("a",)
    with pytest.raises(ValueError):
        allocate((items[0], items[0]), 10)
