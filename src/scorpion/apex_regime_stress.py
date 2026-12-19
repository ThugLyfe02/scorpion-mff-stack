"""Predeclared whole-session path scenarios and fixed-policy survival comparison.

This is deterministic scenario analysis, not a probability model. Preserves
within-session paths and uses a common scenario roster for every candidate.
No candidate is selected or promoted here.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_runner_native import (
    AccountPolicy,
    RunnerReport,
    Session,
    account_survival,
)
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Scenario:
    identity: str
    session_order: tuple[str, ...]
    stress_ticks: int
    extra_roundtrip_cents_per_contract: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        if not self.session_order or len(set(self.session_order)) != len(self.session_order):
            raise ValueError("scenario permutation")
        integer(self.stress_ticks, 0, 100)
        integer(self.extra_roundtrip_cents_per_contract, 0, 100000)


@dataclass(frozen=True, slots=True)
class RegimePolicy:
    sessions: tuple[Session, ...]
    arms: tuple[str, ...]
    delay_ms: int
    account: AccountPolicy
    scenarios: tuple[Scenario, ...]

    def __post_init__(self) -> None:
        integer(self.delay_ms, 0, 120000)
        if (not 2 <= len(self.sessions) <= 128 or not 1 <= len(self.arms) <= 16
                or self.arms != tuple(sorted(set(self.arms)))
                or not 2 <= len(self.scenarios) <= 64
                or len({s.identity for s in self.scenarios}) != len(self.scenarios)
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))):
            raise ValueError("scenario/arm roster")
        ids = tuple(s.identity for s in self.sessions)
        if (any(set(s.session_order) != set(ids) for s in self.scenarios)
                or not any(s.session_order == ids and s.stress_ticks == 0
                           and s.extra_roundtrip_cents_per_contract == 0 for s in self.scenarios)
                or len({(s.session_order, s.stress_ticks, s.extra_roundtrip_cents_per_contract)
                        for s in self.scenarios}) != len(self.scenarios)):
            raise ValueError("scenario must include baseline and unique permutations")
        for arm in self.arms:
            identifier(arm)


@dataclass(frozen=True, slots=True)
class ScenarioCell:
    arm: str
    scenario: str
    state: str
    final_cents: int | None
    first_problem_session: str | None


@dataclass(frozen=True, slots=True)
class ArmEnvelope:
    arm: str
    modeled_survived: int
    modeled_breached: int
    unknown: int
    worst_complete_cents: int | None
    all_scenarios_survived: bool


@dataclass(frozen=True, slots=True)
class RegimeReport:
    policy_sha256: str
    source_sha256: str
    cells: tuple[ScenarioCell, ...]
    envelopes: tuple[ArmEnvelope, ...]
    report_sha256: str
    authority: str = "COUNTERFACTUAL_RESEARCH_ONLY"
    establishes_survival_probability: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def stress(report: RunnerReport, policy: RegimePolicy, seal: Claim, custodian: TrustKey,
           review: Claim, researcher: TrustKey) -> RegimeReport:
    distinct_keys(custodian, researcher)
    pin = stable_hash((report.plan_sha256, report.policy_sha256, policy))
    verify(seal, custodian, "apex-regime-seal", "CUSTODIAN", pin)
    verify(review, researcher, "apex-regime-review", "RESEARCHER",
           stable_hash((pin, report.report_sha256)))
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    if (seal.signed_ms >= review.signed_ms
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", raw))):
        raise ValueError("scenario evidence binding")
    sessions = {s.identity: s for s in policy.sessions}
    ids = [i for s in policy.sessions for i in s.signals]
    lookup = {(p.policy, p.delay_ms, p.stress_ticks, p.signal): p for p in report.paths}
    if (len(lookup) != len(report.paths) or len(ids) != len(set(ids))
            or set(ids) != {p.signal for p in report.paths}
            or set(policy.arms) != {p.policy for p in report.paths}
            or len(ids)*len(policy.arms)*len(policy.scenarios) > 50000):
        raise ValueError("complete scenario input")
    cells: list[ScenarioCell] = []
    envelopes: list[ArmEnvelope] = []
    work = 0
    for arm in policy.arms:
        arm_cells: list[ScenarioCell] = []
        for scenario in policy.scenarios:
            shifted = []
            paths = []
            clock = 1
            for identity in scenario.session_order:
                session = sessions[identity]
                duration = session.end_ns-session.start_ns
                offset = clock-session.start_ns
                shifted.append(Session(identity, clock, clock+duration, session.signals))
                clock += duration+1
                for signal in session.signals:
                    row = lookup.get((arm, policy.delay_ms, scenario.stress_ticks, signal))
                    if row is None:
                        raise ValueError("undeclared scenario execution cell")
                    if any(not session.start_ns <= m.ns < session.end_ns for m in row.marks):
                        raise ValueError("path outside original session")
                    work += len(row.marks)
                    if work > 2_000_000:
                        raise ValueError("scenario mark work bound")
                    # Charge all additional friction at entry, conservative for
                    # trailing floors. Preserve original chronology and quantities.
                    cost = (row.marks[0].executed_quantity*
                            scenario.extra_roundtrip_cents_per_contract if row.marks else 0)
                    marks = tuple(replace(m, ns=m.ns+offset,
                                          liquidation_cents=m.liquidation_cents-cost,
                                          realized_cents=m.realized_cents-cost)
                                  for m in row.marks)
                    net = row.net_cents-cost if row.net_cents is not None else None
                    paths.append(replace(row, marks=marks, net_cents=net))
            values = (report.plan_sha256, report.admission_sha256, report.policy_sha256,
                      tuple(paths))
            counterfactual = RunnerReport(*values, stable_hash(("apex-native-runners-v1", values)))
            result = account_survival(counterfactual, tuple(shifted), policy.account, arm,
                                      policy.delay_ms, scenario.stress_ticks, stop_on_target=False)
            problem = next((s.session for s in result.sessions if s.state != "COMPLETE"), None)
            arm_cells.append(ScenarioCell(arm, scenario.identity, result.status,
                                          result.final_closed_cents, problem))
        cells.extend(arm_cells)
        complete = [c.final_cents for c in arm_cells if c.final_cents is not None]
        breaches = sum(c.state == "MODELED_BREACH" for c in arm_cells)
        survived = len(complete)
        envelopes.append(ArmEnvelope(arm, survived, breaches, len(arm_cells)-survived-breaches,
                                     min(complete) if complete else None,
                                     survived == len(arm_cells)))
    values2 = (pin, report.report_sha256, tuple(cells), tuple(envelopes))
    return RegimeReport(*values2, stable_hash(("apex-regime-stress-v1", values2)))
