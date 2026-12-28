"""Socrates/Omega: bounded research decision-value allocation.

Uses the existing beta-binomial information model; scores are assumption-bound,
not empirical ROI. No purchases, jobs, trading or promotion are authorized.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _number, _pin
from .aegis_axiom import AxiomReport, load_graph
from .aegis_science import _digest
from .execution_meta_labels import _fields, _text
from .paper_research_information import experiment_value_envelope
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Question:
    identity: str
    dependency: str
    endpoint: str
    sessions: int
    adverse: int
    ambiguous: int
    observations: int
    threshold: float
    cost_units: int
    decision_relevance: float


@dataclass(frozen=True, slots=True)
class Allocation:
    identity: str
    status: str
    reason: str
    cost_units: int
    minimum_modeled_value: float
    maximum_modeled_value: float
    value_per_unit: float


@dataclass(frozen=True, slots=True)
class OmegaReport:
    axiom_sha256: str
    budget_units: int
    proposed_units: int
    allocations: tuple[Allocation, ...]
    report_sha256: str
    authority: str = "RESEARCH_PLANNING_ONLY"
    authorizes_compute_spend: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def allocate(
    graph: AxiomReport, questions: tuple[Question, ...], *, budget: int,
) -> OmegaReport:
    if type(budget) is not int or not 0 <= budget <= 100000:
        raise ValueError("omega budget")
    if not 1 <= len(questions) <= 128 or len({q.identity for q in questions}) != len(questions):
        raise ValueError("omega question roster")
    dispositions = {n.identity: n.state for n in graph.dispositions}
    rows: list[Allocation] = []
    eligible: list[tuple[Question, float, float]] = []
    for q in questions:
        _digest(q.identity)
        _digest(q.dependency)
        if (
            type(q.cost_units) is not int or not 1 <= q.cost_units <= 100000
            or not 0 <= q.decision_relevance <= 1
            or not q.endpoint or len(q.endpoint) > 128
        ):
            raise ValueError("omega question scope")
        if dispositions.get(q.dependency) != "REVIEW_REQUIRED":
            rows.append(Allocation(q.identity, "BLOCKED", "DEPENDENCY_UNAVAILABLE",
                                   q.cost_units, 0, 0, 0))
            continue
        value = experiment_value_envelope(
            endpoint=q.endpoint, sessions=q.sessions, confirmed_adverse=q.adverse,
            ambiguous=q.ambiguous, observations=q.observations, threshold=q.threshold,
        )
        lo = value.minimum_expected_value*q.decision_relevance
        hi = value.maximum_expected_value*q.decision_relevance
        if hi <= 1e-12:
            rows.append(Allocation(q.identity, "DEFERRED", "NO_MODELED_DECISION_VALUE",
                                   q.cost_units, lo, hi, 0))
        elif lo <= 1e-12:
            rows.append(Allocation(q.identity, "INVESTIGATE", "PRIOR_SENSITIVE_VALUE",
                                   q.cost_units, lo, hi, 0))
        else:
            eligible.append((q, lo, hi))
    spent = 0
    endpoints: set[tuple[str, str]] = set()
    # Greedy auditable heuristic; not a globally optimal portfolio of experiments.
    for q, lo, hi in sorted(eligible, key=lambda v: (-v[1]/v[0].cost_units, v[0].identity)):
        key = (q.dependency, q.endpoint)
        if key in endpoints:
            status, reason = "DEFERRED", "OVERLAPPING_ENDPOINT"
        elif spent+q.cost_units > budget:
            status, reason = "DEFERRED", "BUDGET"
        else:
            status, reason = "PROPOSED", "CONSERVATIVE_MODELED_VALUE"
            spent += q.cost_units
            endpoints.add(key)
        rows.append(Allocation(q.identity, status, reason, q.cost_units,
                               lo, hi, lo/q.cost_units))
    material = (graph.report_sha256, budget, spent, tuple(sorted(rows, key=lambda v: v.identity)))
    return OmegaReport(*material, stable_hash(("omega-v1", questions, material)))


def load_omega(
    path: Path, pin: str, graph_path: Path, graph_pin: str, *, as_of: datetime,
) -> OmegaReport:
    graph = load_graph(graph_path, graph_pin, as_of=as_of)
    d = _pin(path, pin, 262144)
    _fields(d, {"schema", "authority", "budget", "questions"})
    if d["schema"] != "scorpion.omega.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("omega authority")
    if type(d["budget"]) is not int or not isinstance(d["questions"], list):
        raise ValueError("omega input type")
    if not 1 <= len(d["questions"]) <= 128:
        raise ValueError("omega question bound")
    questions = []
    for row in d["questions"]:
        _fields(row, {"identity", "dependency", "endpoint", "sessions", "adverse",
                      "ambiguous", "observations", "threshold", "cost_units",
                      "decision_relevance"})
        for field in ("sessions", "adverse", "ambiguous", "observations", "cost_units"):
            if type(row[field]) is not int:
                raise ValueError("omega integer field")
        questions.append(Question(
            _text(row["identity"]), _text(row["dependency"]), _text(row["endpoint"]),
            row["sessions"], row["adverse"], row["ambiguous"], row["observations"],
            _number(row["threshold"], 0.000001, 0.999999), row["cost_units"],
            _number(row["decision_relevance"], 0, 1),
        ))
    return allocate(graph, tuple(questions), budget=d["budget"])
