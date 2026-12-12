"""Axiom: immutable research dependency quarantine, never execution authority.

Rebuild from the complete pinned graph. Revocations propagate to descendants;
unknown dependencies and cycles are rejected. A new conclusion needs a new ID.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _pin
from .aegis_science import _aware, _digest
from .execution_meta_labels import _fields, _stamp, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class KnowledgeNode:
    identity: str
    kind: str
    depends_on: tuple[str, ...]
    evidence_sha256: str
    created: datetime
    expires: datetime

    def __post_init__(self) -> None:
        _digest(self.identity)
        _digest(self.evidence_sha256)
        if self.kind not in {"ASSUMPTION", "CLAIM", "MODEL", "METHOD", "STRATEGY"}:
            raise ValueError("axiom node kind")
        if not _aware(self.created) or not _aware(self.expires) or self.created >= self.expires:
            raise ValueError("axiom node clock")
        if len(self.depends_on) > 64 or len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("axiom dependency roster")
        if self.kind != "ASSUMPTION" and not self.depends_on:
            raise ValueError("axiom non-root dependency required")


@dataclass(frozen=True, slots=True)
class Invalidation:
    node: str
    reason: str
    evidence_sha256: str
    observed_at: datetime

    def __post_init__(self) -> None:
        _digest(self.node)
        _digest(self.evidence_sha256)
        if not _aware(self.observed_at) or not self.reason.strip() or len(self.reason) > 512:
            raise ValueError("axiom invalidation scope")


@dataclass(frozen=True, slots=True)
class NodeDisposition:
    identity: str
    state: str
    direct_reasons: tuple[str, ...]
    blocked_dependencies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AxiomReport:
    graph_sha256: str
    as_of: datetime
    dispositions: tuple[NodeDisposition, ...]
    invalidation_sha256: str
    report_sha256: str
    authority: str = "RESEARCH_QUARANTINE_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    verifies_source_authenticity: bool = False


def assess_graph(
    nodes: tuple[KnowledgeNode, ...], invalidations: tuple[Invalidation, ...],
    *, as_of: datetime,
) -> AxiomReport:
    if not _aware(as_of) or not 1 <= len(nodes) <= 4096 or len(invalidations) > 8192:
        raise ValueError("axiom graph bounds")
    by_id = {n.identity: n for n in nodes}
    if len(by_id) != len(nodes):
        raise ValueError("axiom duplicate identity")
    children: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {}
    direct: dict[str, set[str]] = defaultdict(set)
    for n in nodes:
        indegree[n.identity] = len(n.depends_on)
        if n.created > as_of:
            direct[n.identity].add("NOT_YET_AVAILABLE")
        if n.expires <= as_of:
            direct[n.identity].add("EXPIRED")
        for dep in n.depends_on:
            if dep not in by_id:
                raise ValueError("axiom unknown dependency")
            if by_id[dep].created > n.created:
                raise ValueError("axiom dependency unavailable at creation")
            children[dep].append(n.identity)
    for invalidation in invalidations:
        if invalidation.node not in by_id:
            raise ValueError("axiom unknown invalidation target")
        if invalidation.observed_at < by_id[invalidation.node].created:
            raise ValueError("axiom invalidation precedes node")
        if invalidation.observed_at <= as_of:
            direct[invalidation.node].add("INVALIDATED:"+invalidation.evidence_sha256)
    queue = deque(sorted(k for k, v in indegree.items() if v == 0))
    result: dict[str, NodeDisposition] = {}
    while queue:
        key = queue.popleft()
        blocked = tuple(sorted(
            dep for dep in by_id[key].depends_on if result[dep].state == "QUARANTINED"
        ))
        reasons = tuple(sorted(direct[key]))
        result[key] = NodeDisposition(
            key, "QUARANTINED" if reasons or blocked else "REVIEW_REQUIRED",
            reasons, blocked,
        )
        for child in sorted(children[key]):
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(result) != len(nodes):
        raise ValueError("axiom dependency cycle")
    graph_hash = stable_hash(tuple(sorted(nodes, key=lambda n: n.identity)))
    invalid_hash = stable_hash(tuple(sorted(invalidations, key=stable_hash)))
    material = (graph_hash, as_of, tuple(result[k] for k in sorted(result)), invalid_hash)
    return AxiomReport(*material, stable_hash(("axiom-v1", material)))


def load_graph(path: Path, pin: str, *, as_of: datetime) -> AxiomReport:
    d = _pin(path, pin, 8 << 20)
    _fields(d, {"schema", "authority", "nodes", "invalidations"})
    if d["schema"] != "scorpion.axiom-graph.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("axiom graph authority")
    if not isinstance(d["nodes"], list) or not 1 <= len(d["nodes"]) <= 4096:
        raise ValueError("axiom node bound")
    if not isinstance(d["invalidations"], list) or len(d["invalidations"]) > 8192:
        raise ValueError("axiom invalidation bound")
    nodes = []
    for row in d["nodes"]:
        _fields(row, {"identity", "kind", "depends_on", "evidence_sha256", "created", "expires"})
        if not isinstance(row["depends_on"], list) or len(row["depends_on"]) > 64:
            raise ValueError("axiom dependency bound")
        nodes.append(KnowledgeNode(
            _text(row["identity"]), _text(row["kind"]),
            tuple(_text(v) for v in row["depends_on"]), _text(row["evidence_sha256"]),
            _stamp(row["created"]), _stamp(row["expires"]),
        ))
    invalidations = []
    for row in d["invalidations"]:
        _fields(row, {"node", "reason", "evidence_sha256", "observed_at"})
        invalidations.append(Invalidation(
            _text(row["node"]), _text(row["reason"]), _text(row["evidence_sha256"]),
            _stamp(row["observed_at"]),
        ))
    return assess_graph(tuple(nodes), tuple(invalidations), as_of=as_of)


@dataclass(frozen=True, slots=True)
class EvidenceDiff:
    identity: str
    before: str
    after: str
    reasons: tuple[str, ...]
    blocked_dependencies: tuple[str, ...]


def diff_reports(before: AxiomReport, after: AxiomReport) -> tuple[EvidenceDiff, ...]:
    if before.graph_sha256 != after.graph_sha256 or before.as_of > after.as_of:
        raise ValueError("axiom diff requires same graph and forward time")
    old = {n.identity: n for n in before.dispositions}
    return tuple(
        EvidenceDiff(n.identity, old[n.identity].state, n.state,
                     n.direct_reasons, n.blocked_dependencies)
        for n in after.dispositions if old[n.identity] != n
    )
