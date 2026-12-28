"""Offline descriptive research evidence accounting.

Declared provenance is not independently authenticated. No statistical
significance, execution authority, or promotion authority is inferred.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Observation:
    identity: str
    claim: str
    roots: tuple[str, ...]
    direction: int
    cost: int


@dataclass(frozen=True, slots=True)
class EvidenceCapital:
    claim: str
    observations: int
    provenance_clusters: int
    supporting_clusters: int
    opposing_clusters: int
    mixed_clusters: int
    total_cost: int


def account(rows: tuple[Observation, ...]) -> tuple[EvidenceCapital, ...]:
    """Group evidence sharing any declared root, including transitive overlap.

    Counts describe declared provenance only, not statistical independence.
    Costs are caller-supplied integer units, not verified expenditure.
    """
    if len(rows) > 10000:
        raise ValueError("observation bound")
    identities: set[str] = set()
    grouped: dict[str, list[Observation]] = {}
    edges = 0
    for row in rows:
        for item in (row.identity, row.claim, *row.roots):
            if not isinstance(item, str) or not item or len(item) > 128:
                raise ValueError("identifier")
        if row.identity in identities:
            raise ValueError("duplicate observation")
        identities.add(row.identity)
        edges += len(row.roots)
        if not row.roots or edges > 100000 or len(set(row.roots)) != len(row.roots):
            raise ValueError("provenance bound")
        if type(row.direction) is not int or row.direction not in (-1, 1):
            raise ValueError("direction")
        if type(row.cost) is not int or not 0 <= row.cost <= 10**12:
            raise ValueError("cost")
        grouped.setdefault(row.claim, []).append(row)

    reports = []
    for claim, group in sorted(grouped.items()):
        parents = list(range(len(group)))
        sizes = [1] * len(group)

        owner: dict[str, int] = {}
        for i, row in enumerate(group):
            for root in row.roots:
                _union(parents, sizes, i, owner.setdefault(root, i))
        directions: dict[int, set[int]] = {}
        for i, row in enumerate(group):
            directions.setdefault(_find(parents, i), set()).add(row.direction)
        reports.append(EvidenceCapital(
            claim, len(group), len(directions),
            sum(v == {1} for v in directions.values()),
            sum(v == {-1} for v in directions.values()),
            sum(v == {-1, 1} for v in directions.values()),
            sum(row.cost for row in group),
        ))
    return tuple(reports)


def _find(parents: list[int], i: int) -> int:
    while parents[i] != i:
        parents[i] = parents[parents[i]]
        i = parents[i]
    return i


def _union(parents: list[int], sizes: list[int], a: int, b: int) -> None:
    a, b = _find(parents, a), _find(parents, b)
    if a == b:
        return
    if sizes[a] < sizes[b]:
        a, b = b, a
    parents[b] = a
    sizes[a] += sizes[b]
