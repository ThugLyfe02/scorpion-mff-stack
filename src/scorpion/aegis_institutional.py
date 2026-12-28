"""Executable institutional research controls, strictly offline.

Synthetic truth is used to test experimental machinery, not to infer market edge.
"""
from __future__ import annotations

from dataclasses import dataclass

from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Opportunity:
    identity: int
    regime: str
    evidence: int
    cost: int
    protected: bool
    valid: bool | None


@dataclass(frozen=True, slots=True)
class Constitution:
    name: str
    threshold: int
    budget: int


@dataclass(frozen=True, slots=True)
class Decision:
    identity: int
    accepted: bool
    loss_lower: int
    loss_upper: int
    spent: int


@dataclass(frozen=True, slots=True)
class ConstitutionScore:
    name: str
    decisions: tuple[Decision, ...]
    loss_lower: int
    loss_upper: int
    regret_lower: int
    regret_upper: int
    protected_acceptances: int
    spent: int


def constitution_arena(
    cases: tuple[Opportunity, ...], rules: tuple[Constitution, ...],
) -> tuple[ConstitutionScore, ...]:
    if not 1 <= len(cases) <= 4096 or not 2 <= len(rules) <= 32:
        raise ValueError("constitution roster bound")
    if len({c.identity for c in cases}) != len(cases):
        raise ValueError("duplicate opportunity")
    if len({r.name for r in rules}) != len(rules):
        raise ValueError("duplicate constitution")
    for c in cases:
        if not 0 <= c.evidence <= 100 or not 1 <= c.cost <= 1000:
            raise ValueError("opportunity range")
    panels: list[tuple[Decision, ...]] = []
    for rule in rules:
        if not 0 <= rule.threshold <= 100 or not 0 <= rule.budget <= 100000:
            raise ValueError("constitution policy range")
        spent = 0
        rows = []
        for c in cases:
            accepted = not c.protected and c.evidence >= rule.threshold
            accepted = accepted and spent+c.cost <= rule.budget
            cost = c.cost if accepted else 0
            spent += cost
            # Invalid acceptance costs five, missed valid discovery costs two.
            # Protected opportunities are never eligible, regardless of label.
            if c.protected:
                lo = hi = 0
            elif c.valid is None:
                lo, hi = 0, 5 if accepted else 2
            else:
                lo = hi = 5 if accepted and not c.valid else 2 if not accepted and c.valid else 0
            rows.append(Decision(c.identity, accepted, lo, hi, cost))
        panels.append(tuple(rows))
    ref = panels[0]
    scores = []
    for rule, panel in zip(rules, panels, strict=True):
        # Same action on the same unknown outcome has exactly zero paired regret.
        low = high = 0
        for a, b in zip(panel, ref, strict=True):
            if a.accepted != b.accepted:
                low += a.loss_lower-b.loss_upper
                high += a.loss_upper-b.loss_lower
        scores.append(ConstitutionScore(
            rule.name, panel, sum(v.loss_lower for v in panel),
            sum(v.loss_upper for v in panel), low, high,
            sum(c.protected and d.accepted for c, d in zip(cases, panel, strict=True)),
            sum(v.spent for v in panel),
        ))
    return tuple(scores)


@dataclass(frozen=True, slots=True)
class LearningRow:
    index: int
    active_probability: float
    frozen_probability: float
    outcome: int
    active_loss: float
    frozen_loss: float


@dataclass(frozen=True, slots=True)
class SilentResult:
    name: str
    rows: tuple[LearningRow, ...]
    active_loss: float
    frozen_loss: float
    active_updates: int
    frozen_updates: int


def silent_experiment(name: str, outcomes: tuple[int, ...]) -> SilentResult:
    if not 1 <= len(outcomes) <= 4096 or any(type(y) is not int or y not in (0, 1)
                                             for y in outcomes):
        raise ValueError("silent outcome roster")
    active, frozen = 0.5, 0.5
    rows = []
    for index, y in enumerate(outcomes):
        # Score before updating; frozen arm receives the same observations.
        rows.append(LearningRow(index, active, frozen, y, (active-y)**2, (frozen-y)**2))
        active = 0.25*y+0.75*active
    return SilentResult(name, tuple(rows), sum(r.active_loss for r in rows),
                        sum(r.frozen_loss for r in rows), len(rows), 0)


@dataclass(frozen=True, slots=True)
class InstitutionalReport:
    constitutions: tuple[ConstitutionScore, ...]
    silence: tuple[SilentResult, ...]
    checks: tuple[tuple[str, bool], ...]
    passed: bool
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    certifies_economic_value: bool = False


def run_institutional_lab() -> InstitutionalReport:
    cases = tuple(Opportunity(i, ("STABLE", "SHIFT")[i%2], i%101, 1+i%5,
                              i%13 == 0, None if i%17 == 0 else i%7 < 4)
                  for i in range(256))
    rules = (Constitution("REFERENCE", 60, 500), Constitution("CONSERVATIVE", 85, 500),
             Constitution("DISCOVERY", 30, 500), Constitution("BUDGETED", 60, 100))
    scores = constitution_arena(cases, rules)
    silence = (
        silent_experiment("PERSISTENT", (1,)*100),
        silent_experiment("ALTERNATING", (0, 1)*50),
        silent_experiment("REVERSAL", (1,)*50+(0,)*50),
    )
    checks = (
        ("PROTECTED_DENIAL", all(s.protected_acceptances == 0 for s in scores)),
        ("FIXED_DENOMINATOR", all(len(s.decisions) == len(cases) for s in scores)),
        ("BUDGET_ENFORCEMENT", all(s.spent <= r.budget
                                   for s, r in zip(scores, rules, strict=True))),
        ("REFERENCE_ZERO_REGRET", scores[0].regret_lower == scores[0].regret_upper == 0),
        ("UNKNOWN_NOT_ZERO", any(d.loss_upper > d.loss_lower for d in scores[0].decisions)),
        ("SILENCE_IMMUTABLE", all(s.frozen_updates == 0 for s in silence)),
        ("LEARNING_CAN_HELP", silence[0].active_loss < silence[0].frozen_loss),
        ("LEARNING_CAN_HURT", silence[1].active_loss > silence[1].frozen_loss),
        ("PREFIX_CAUSALITY", silent_experiment("PREFIX", (1,)*50).rows == silence[2].rows[:50]),
    )
    material = (scores, silence, checks, all(v for _, v in checks))
    return InstitutionalReport(*material, stable_hash(("institutional-lab-v1", material)))
