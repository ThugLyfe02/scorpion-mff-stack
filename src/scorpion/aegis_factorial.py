"""Matched two-component ablation effects, based on pinned experimental observations.

Descriptive factorial contrasts only. No claim of causal identification,
measurement authenticity, or permission to remove a component.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from .aegis_ablation import plan_ablations
from .aegis_arena import _number, _pin
from .aegis_science import _digest
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class FactorialReport:
    plan_sha256: str
    observations_sha256: str
    components: tuple[str, str]
    planned_cases: int
    complete_cases: int
    mean_a_loss: float | None
    mean_b_loss: float | None
    mean_joint_loss: float | None
    mean_interaction_loss: float | None
    interaction_interval: tuple[float, float]
    status: str
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_removal: bool = False
    authorizes_orders: bool = False


def evaluate_factorial(
    plan: Path, plan_pin: str, observations: Path, observations_pin: str,
) -> FactorialReport:
    proposal = plan_ablations(plan, plan_pin)
    data = _pin(observations, observations_pin, 4 << 20)
    _fields(data, {"schema", "authority", "plan_sha256", "components", "cases", "rows"})
    if (
        data["schema"] != "scorpion.factorial.v1" or data["authority"] != "RESEARCH_ONLY"
        or data["plan_sha256"] != plan_pin
    ):
        raise ValueError("factorial scope")
    names = data["components"]
    if not isinstance(names, list) or len(names) != 2:
        raise ValueError("factorial component pair")
    a, b = sorted(_text(v) for v in names)
    allowed = {e.removed for e in proposal.experiments if e.status == "EXPERIMENT_PROPOSED"}
    if a == b or not {(a,), (b,), (a, b)}.issubset(allowed):
        raise ValueError("factorial protected or unplanned ablation")
    roster = data["cases"]
    if not isinstance(roster, list) or not 1 <= len(roster) <= 4096:
        raise ValueError("factorial case roster")
    cases = tuple(_text(v) for v in roster)
    for case in cases:
        _digest(case)
    if len(set(cases)) != len(cases):
        raise ValueError("factorial duplicate case")
    if not isinstance(data["rows"], list) or len(data["rows"]) > 4*len(cases):
        raise ValueError("factorial row bound")
    values: dict[tuple[str, str], float] = {}
    case_set = set(cases)
    for row in data["rows"]:
        _fields(row, {"case", "arm", "loss"})
        case, arm = _text(row["case"]), _text(row["arm"])
        key = (case, arm)
        if case not in case_set or arm not in {"FULL", "A", "B", "AB"} or key in values:
            raise ValueError("factorial observation identity")
        values[key] = _number(row["loss"], 0, 1)
    contrasts: list[tuple[float, float, float, float]] = []
    for case in cases:
        if not all((case, arm) in values for arm in ("FULL", "A", "B", "AB")):
            continue
        f, x, y, z = (values[(case, arm)] for arm in ("FULL", "A", "B", "AB"))
        contrasts.append((x-f, y-f, z-f, z-x-y+f))
    n, complete = len(cases), len(contrasts)
    means = tuple(statistics.fmean(row[i] for row in contrasts) if complete else None
                  for i in range(4))
    # Unobserved interaction contrasts have support [-2,2], never zero.
    total = sum(row[3] for row in contrasts)
    interval = ((total-2*(n-complete))/n, (total+2*(n-complete))/n)
    material = (plan_pin, observations_pin, (a, b), n, complete,
                means[0], means[1], means[2], means[3], interval,
                "REVIEW_REQUIRED" if complete == n else "INCOMPLETE")
    return FactorialReport(*material, stable_hash(("factorial-v1", material)))
