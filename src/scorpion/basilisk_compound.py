"""Basilisk offline research dependency and allocation contracts.

No execution, deployment, network, or promotion authority.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class Artifact:
    identity: str
    parents: tuple[str, ...] = ()


def invalidation_closure(
    artifacts: tuple[Artifact, ...], invalid: frozenset[str],
) -> tuple[str, ...]:
    """Validate a bounded DAG and return all affected identities."""
    if len(artifacts) > 10000:
        raise ValueError("artifact bound")
    nodes = {a.identity: a for a in artifacts}
    if len(nodes) != len(artifacts) or any(not k or len(k) > 128 for k in nodes):
        raise ValueError("artifact identity")
    if not invalid <= nodes.keys():
        raise ValueError("unknown invalidation root")
    children: dict[str, list[str]] = {k: [] for k in nodes}
    degree = {}
    edges = 0
    for a in artifacts:
        edges += len(a.parents)
        if edges > 100000:
            raise ValueError("edge bound")
        if len(set(a.parents)) != len(a.parents):
            raise ValueError("duplicate dependency")
        degree[a.identity] = len(a.parents)
        for p in a.parents:
            if p not in nodes:
                raise ValueError("unknown dependency")
            children[p].append(a.identity)
    ready = deque(k for k, v in degree.items() if v == 0)
    seen = 0
    affected = set(invalid)
    while ready:
        k = ready.popleft()
        seen += 1
        for child in children[k]:
            if k in affected:
                affected.add(child)
            degree[child] -= 1
            if degree[child] == 0:
                ready.append(child)
    if seen != len(nodes):
        raise ValueError("cyclic dependency")
    return tuple(sorted(affected))


@dataclass(frozen=True, slots=True)
class Opportunity:
    identity: str
    fingerprint: str
    value: int
    cost: int


def allocate(
    opportunities: tuple[Opportunity, ...], budget: int,
    completed: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """Deterministic greedy research allocation; not an optimal knapsack solver."""
    if type(budget) is not int or not 0 <= budget <= 10**12:
        raise ValueError("budget")
    if len(opportunities) > 10000 or len(completed) > 100000:
        raise ValueError("roster bound")
    if len({o.identity for o in opportunities}) != len(opportunities):
        raise ValueError("duplicate opportunity")
    for o in opportunities:
        if not o.identity or len(o.identity) > 128 or not o.fingerprint:
            raise ValueError("opportunity identity")
        if len(o.fingerprint) > 128:
            raise ValueError("fingerprint bound")
        if type(o.cost) is not int or not 1 <= o.cost <= 10**12:
            raise ValueError("cost")
        if type(o.value) is not int or not 0 <= o.value <= 10**12:
            raise ValueError("value")
    ordered = sorted(
        opportunities, key=lambda o: (-Fraction(o.value, o.cost), o.identity),
    )
    used = set(completed)
    selected = []
    for o in ordered:
        if o.value and o.cost <= budget and o.fingerprint not in used:
            selected.append(o.identity)
            used.add(o.fingerprint)
            budget -= o.cost
    return tuple(selected)
