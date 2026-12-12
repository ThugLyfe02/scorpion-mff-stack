"""Ghost: dependency-aware research continuity from original pinned evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _pin
from .aegis_axiom import load_graph
from .aegis_science import _digest
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Capability:
    name: str
    dependencies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Continuity:
    name: str
    status: str
    blocked: tuple[str, ...]
    unknown: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GhostReport:
    graph_sha256: str
    capabilities: tuple[Continuity, ...]
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def assess_continuity(
    manifest: Path, pin: str, graph: Path, graph_pin: str, *, as_of: datetime,
) -> GhostReport:
    evidence = load_graph(graph, graph_pin, as_of=as_of)
    data = _pin(manifest, pin, 262144)
    _fields(data, {"schema", "authority", "capabilities"})
    if data["schema"] != "scorpion.ghost.v1" or data["authority"] != "RESEARCH_ONLY":
        raise ValueError("ghost authority")
    if not isinstance(data["capabilities"], list) or not 1 <= len(data["capabilities"]) <= 256:
        raise ValueError("ghost capability roster")
    states = {n.identity: n.state for n in evidence.dispositions}
    names: set[str] = set()
    results = []
    for row in data["capabilities"]:
        _fields(row, {"name", "dependencies"})
        name = _text(row["name"])
        if not name or len(name) > 128 or name in names:
            raise ValueError("ghost capability identity")
        names.add(name)
        if not isinstance(row["dependencies"], list) or not 1 <= len(row["dependencies"]) <= 64:
            raise ValueError("ghost dependency roster")
        deps = tuple(_text(v) for v in row["dependencies"])
        for dep in deps:
            _digest(dep)
        if len(set(deps)) != len(deps):
            raise ValueError("ghost duplicate dependency")
        blocked = tuple(sorted(v for v in deps if states.get(v) == "QUARANTINED"))
        unknown = tuple(sorted(v for v in deps if v not in states))
        status = "SUSPENDED" if blocked or unknown else "REVIEW_REQUIRED"
        results.append(Continuity(name, status, blocked, unknown))
    rows = tuple(sorted(results, key=lambda v: v.name))
    return GhostReport(evidence.report_sha256, rows,
                       stable_hash(("ghost-v1", pin, evidence.report_sha256, rows)))
