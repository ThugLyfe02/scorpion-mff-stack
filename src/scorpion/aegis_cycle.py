"""Ouroboros: one bounded, reproducible review cycle over pinned original inputs.

No recursive calls, agent execution, trusted caller-supplied results or deployment.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_axiom import AxiomReport, load_graph
from .aegis_court import CourtReport, load_court
from .aegis_foundry import FoundryReport, run_foundry
from .aegis_ghost import GhostReport, assess_continuity
from .aegis_hydra import HydraReport, load_hydra
from .aegis_institutional import InstitutionalReport, run_institutional_lab
from .aegis_mirage import MirageReport, run_mirage
from .aegis_nemesis import NemesisReport, run_nemesis
from .aegis_omega import OmegaReport, load_omega
from .aegis_science import _aware, _digest
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Source:
    path: Path
    sha256: str

    def __post_init__(self) -> None:
        _digest(self.sha256)


@dataclass(frozen=True, slots=True)
class ReviewCycle:
    as_of: datetime
    axiom: AxiomReport
    court: CourtReport
    hydra: HydraReport
    ghost: GhostReport
    omega: OmegaReport
    mirage: MirageReport
    foundry: FoundryReport
    institutional: InstitutionalReport
    nemesis: NemesisReport
    blockers: tuple[str, ...]
    proposed_research_units: int
    status: str
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_compute_spend: bool = False
    authorizes_promotion: bool = False


def review_cycle(
    *, graph: Source, court: Source, hydra: Source, ghost: Source, omega: Source,
    as_of: datetime,
) -> ReviewCycle:
    if not _aware(as_of):
        raise ValueError("ouroboros evaluation clock")
    axiom = load_graph(graph.path, graph.sha256, as_of=as_of)
    calibration = load_court(court.path, court.sha256, as_of=as_of)
    validators = load_hydra(hydra.path, hydra.sha256, as_of=as_of)
    continuity = assess_continuity(
        ghost.path, ghost.sha256, graph.path, graph.sha256, as_of=as_of,
    )
    allocation = load_omega(
        omega.path, omega.sha256, graph.path, graph.sha256, as_of=as_of,
    )
    if continuity.graph_sha256 != axiom.report_sha256 or (
        allocation.axiom_sha256 != axiom.report_sha256
    ):
        raise ValueError("ouroboros dependency snapshot mismatch")
    mirage, foundry = run_mirage(), run_foundry()
    institutional, nemesis = run_institutional_lab(), run_nemesis()
    blockers = {"INDEPENDENT_CUSTODY_AND_AUTHORIZATION_REQUIRED",
                "HOLDOUT_INDEPENDENCE_NOT_ESTABLISHED",
                "EXTERNAL_PAPER_EVIDENCE_NOT_EVALUATED"}
    if not institutional.passed:
        blockers.add("INSTITUTIONAL_REGRESSION")
    if not nemesis.passed:
        blockers.add("REWARD_INTEGRITY_REGRESSION")
    if not mirage.passed:
        blockers.add("VALIDATOR_REGRESSION")
    if not foundry.passed:
        blockers.add("RUNTIME_INVARIANT_REGRESSION")
    if any(v.state == "QUARANTINED" for v in axiom.dispositions):
        blockers.add("QUARANTINED_KNOWLEDGE")
    if any(v.status == "SUSPENDED" for v in continuity.capabilities):
        blockers.add("CAPABILITY_SUSPENSION")
    if any(v.status == "INCOMPLETE" for v in calibration.scores):
        blockers.add("INCOMPLETE_FORECAST_EVIDENCE")
    incumbent = next(v for v in validators.scores if v.revision == validators.incumbent)
    if incumbent.exact != incumbent.cases:
        blockers.add("INCUMBENT_VALIDATOR_FAILURE")
    # A proposed allocation is withheld if the research verification machinery fails.
    withheld = (not mirage.passed or not foundry.passed or not institutional.passed
                or not nemesis.passed or incumbent.exact != incumbent.cases)
    units = 0 if withheld else allocation.proposed_units
    status = "REHEARSAL_FAILED" if withheld else "REVIEW_REQUIRED"
    material = (as_of, axiom, calibration, validators, continuity, allocation,
                mirage, foundry, institutional, nemesis, tuple(sorted(blockers)), units, status)
    pins = tuple(v.sha256 for v in (graph, court, hydra, ghost, omega))
    return ReviewCycle(*material, stable_hash(("ouroboros-v2", pins, material)))
