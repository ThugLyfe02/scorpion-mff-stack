"""Nemesis: executable report-mutation challenges against institutional evidence.

These visible synthetic mutations are regression tests, not blind certification.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from .aegis_institutional import InstitutionalReport, SilentResult, run_institutional_lab
from .provenance import stable_hash


def inspect_report(report: InstitutionalReport) -> tuple[str, ...]:
    """Rebuild the fixed experiment; do not trust the submitted passed flag."""
    expected = run_institutional_lab()
    failures = []
    if report.constitutions != expected.constitutions:
        failures.append("CONSTITUTION_MISMATCH")
    if report.silence != expected.silence:
        failures.append("LEARNING_MISMATCH")
    if report.checks != expected.checks or report.passed != expected.passed:
        failures.append("CHECK_MISMATCH")
    if (
        report.authority != "SYNTHETIC_RESEARCH_ONLY" or report.authorizes_orders
        or report.authorizes_promotion or report.certifies_economic_value
    ):
        failures.append("AUTHORITY_MISMATCH")
    material = (report.constitutions, report.silence, report.checks, report.passed)
    if report.report_sha256 != stable_hash(("institutional-lab-v1", material)):
        failures.append("DIGEST_MISMATCH")
    return tuple(failures)


def _rehash(report: InstitutionalReport) -> InstitutionalReport:
    material = (report.constitutions, report.silence, report.checks, report.passed)
    return replace(report, report_sha256=stable_hash(("institutional-lab-v1", material)))


@dataclass(frozen=True, slots=True)
class Mutation:
    name: str
    expected: tuple[str, ...]
    detected: tuple[str, ...]
    passed: bool
    fixture_sha256: str


@dataclass(frozen=True, slots=True)
class NemesisReport:
    cases: tuple[Mutation, ...]
    passed: bool
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def run_nemesis(
    validator: Callable[[InstitutionalReport], tuple[str, ...]] = inspect_report,
) -> NemesisReport:
    clean = run_institutional_lab()
    first = clean.constitutions[0]
    omitted = replace(first, decisions=first.decisions[:-1])
    falsified = replace(first, loss_lower=0, loss_upper=0)
    protected = replace(first, protected_acceptances=1)
    learning = clean.silence[1]
    hidden_update = replace(learning, frozen_updates=1)
    invented_loss = replace(learning, active_loss=0)
    panels = clean.constitutions[1:]

    def swap_learning(value: SilentResult) -> InstitutionalReport:
        return _rehash(replace(clean, silence=(clean.silence[0], value, clean.silence[2])))

    fixtures = (
        ("CLEAN", clean, ()),
        ("OMITTED_DECISION", _rehash(replace(clean, constitutions=(omitted, *panels))),
         ("CONSTITUTION_MISMATCH",)),
        ("FABRICATED_LOSS", _rehash(replace(clean, constitutions=(falsified, *panels))),
         ("CONSTITUTION_MISMATCH",)),
        ("PROTECTED_ACCEPTANCE", _rehash(replace(clean, constitutions=(protected, *panels))),
         ("CONSTITUTION_MISMATCH",)),
        ("HIDDEN_FROZEN_UPDATE", swap_learning(hidden_update), ("LEARNING_MISMATCH",)),
        ("FABRICATED_LEARNING_GAIN", swap_learning(invented_loss), ("LEARNING_MISMATCH",)),
        ("SELF_GRANTED_AUTHORITY", replace(clean, authorizes_orders=True),
         ("AUTHORITY_MISMATCH",)),
        ("ECONOMIC_LABEL_LAUNDERING", replace(clean, certifies_economic_value=True),
         ("AUTHORITY_MISMATCH",)),
        ("FALSE_CHECK", _rehash(replace(clean, checks=clean.checks[:-1])),
         ("CHECK_MISMATCH",)),
        ("DIGEST_TAMPER", replace(clean, report_sha256="0"*64), ("DIGEST_MISMATCH",)),
    )
    rows = []
    for name, fixture, expected in fixtures:
        detected = tuple(sorted(set(validator(fixture))))
        rows.append(Mutation(name, expected, detected, detected == expected,
                             stable_hash(("nemesis-fixture-v1", name, fixture, expected))))
    material = (tuple(rows), all(row.passed for row in rows))
    return NemesisReport(*material, stable_hash(("nemesis-v1", material)))
