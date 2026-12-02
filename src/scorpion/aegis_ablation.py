"""Protected research ablation planning. No removal, deployment or order authority."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .aegis_arena import _pin
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash

# These responsibilities cannot be removed by a research ablation proposal.
PROTECTED = frozenset({
    "risk", "reconciliation", "authorization", "durable_ledger", "evidence_integrity",
    "temporal_integrity", "safety_latch", "custody", "independent_review",
})


@dataclass(frozen=True, slots=True)
class Component:
    name: str
    dependencies: tuple[str, ...]
    cpu_ns: int
    value_established: bool


@dataclass(frozen=True, slots=True)
class Ablation:
    removed: tuple[str, ...]
    affected: tuple[str, ...]
    status: str
    reasons: tuple[str, ...]
    declared_cpu_ns: int


@dataclass(frozen=True, slots=True)
class AblationPlan:
    input_sha256: str
    debt_candidates: tuple[str, ...]
    experiments: tuple[Ablation, ...]
    report_sha256: str
    authority: str = "RESEARCH_PLANNING_ONLY"
    verifies_component_inventory: bool = False
    authorizes_removal: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def plan_ablations(path: Path, pin: str) -> AblationPlan:
    data = _pin(path, pin, 262144)
    _fields(data, {"schema", "authority", "components", "maximum_experiments"})
    if data["schema"] != "scorpion.singularity-ablation.v1" or (
        data["authority"] != "RESEARCH_ONLY"
    ):
        raise ValueError("ablation scope")
    limit = data["maximum_experiments"]
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("ablation experiment budget")
    if not isinstance(data["components"], list) or not 1 <= len(data["components"]) <= 256:
        raise ValueError("component roster")
    components: dict[str, Component] = {}
    for row in data["components"]:
        _fields(row, {"name", "dependencies", "cpu_ns", "value_established"})
        name = _text(row["name"])
        if not name or len(name) > 128 or name in components:
            raise ValueError("component identity")
        if not isinstance(row["dependencies"], list) or len(row["dependencies"]) > 64:
            raise ValueError("component dependency roster")
        deps = tuple(sorted(_text(v) for v in row["dependencies"]))
        if len(set(deps)) != len(deps) or name in deps:
            raise ValueError("component duplicate or self dependency")
        cpu, established = row["cpu_ns"], row["value_established"]
        if type(cpu) is not int or not 0 <= cpu <= 10**15 or type(established) is not bool:
            raise ValueError("component measurement declaration")
        components[name] = Component(name, deps, cpu, established)
    if not PROTECTED.issubset(components):
        raise ValueError("protected responsibility roster missing")
    for c in components.values():
        if any(d not in components for d in c.dependencies):
            raise ValueError("unknown component dependency")
    remaining = set(components)
    while remaining:
        ready = {n for n in remaining if not remaining.intersection(components[n].dependencies)}
        if not ready:
            raise ValueError("component dependency cycle")
        remaining -= ready

    debt = tuple(c.name for c in sorted(components.values(), key=lambda c: (-c.cpu_ns, c.name))
                 if c.name not in PROTECTED and not c.value_established)
    # Reserve coverage for joint removals rather than spending the entire budget on singletons.
    targets = debt[:min(16, (limit+1)//2)]
    selections: list[tuple[str, ...]] = [(n,) for n in targets]
    selections.extend((a, b) for i, a in enumerate(targets) for b in targets[i+1:])
    experiments = []
    for removed in selections[:limit]:
        affected = set(removed)
        while True:
            extra = {c.name for c in components.values() if affected.intersection(c.dependencies)}
            if extra.issubset(affected):
                break
            affected.update(extra)
        reasons = []
        if affected.intersection(PROTECTED):
            reasons.append("PROTECTED_DEPENDENCY")
        if affected-set(removed):
            reasons.append("DEPENDENT_COMPONENT_REVIEW_REQUIRED")
        experiments.append(Ablation(
            tuple(sorted(removed)), tuple(sorted(affected)),
            "BLOCKED" if reasons else "EXPERIMENT_PROPOSED",
            tuple(reasons), sum(components[n].cpu_ns for n in removed),
        ))
    material = (pin, debt, tuple(experiments))
    return AblationPlan(*material, stable_hash(("ablation-plan-v1", material)))
