"""Darwin: bounded research accountability from rebuilt Court and Hydra evidence.

No automatic agent retirement, training, compute grants, or execution authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_court import load_court
from .aegis_hydra import load_hydra
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ImprovementPlan:
    subject: str
    domain: str
    disposition: str
    findings: tuple[str, ...]
    required_experiments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DarwinReport:
    court_sha256: str
    hydra_sha256: str
    plans: tuple[ImprovementPlan, ...]
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_promotion: bool = False


def assess_agents(
    court: Path, court_pin: str, hydra: Path, hydra_pin: str, *, as_of: datetime,
) -> DarwinReport:
    forecasts = load_court(court, court_pin, as_of=as_of)
    validators = load_hydra(hydra, hydra_pin, as_of=as_of)
    plans = []
    for score in forecasts.scores:
        findings: list[str] = []
        experiments: list[str] = []
        if score.status == "INCOMPLETE":
            findings.append("INCOMPLETE_ROSTER")
            experiments.append("RECONCILE_MISSING_FORECASTS_AND_OUTCOMES")
        if score.confident_errors:
            findings.append("CONFIDENT_ERRORS_OBSERVED")
            experiments.append("FRESH_CALIBRATION_AND_HIGH_CONFIDENCE_ERROR_AUDIT")
        if score.paired_gain_upper < 0:
            findings.append("ADVERSE_PAIRED_BOUND")
            experiments.append("REPLICATE_AGAINST_FROZEN_REFERENCE_ON_NEW_ROSTER")
        if score.paired_gain_lower <= 0:
            findings.append("INCREMENTAL_GAIN_UNESTABLISHED")
        disposition = "IMPROVEMENT_REVIEW" if experiments else "REVIEW_REQUIRED"
        plans.append(ImprovementPlan(score.agent, "FORECAST", disposition,
                                     tuple(findings), tuple(experiments)))
    for score_v in validators.scores:
        defects = []
        repairs = []
        if score_v.missing_cases:
            defects.append("MISSING_CHALLENGES")
            repairs.append("COMPLETE_NEW_CHALLENGE_ROSTER")
        if score_v.missed_findings:
            defects.append("MISSED_INTEGRITY_FINDINGS")
            repairs.append("DEVELOP_REGRESSION_FIXTURES_AND_TEST_UNSEEN_FAILURES")
        if score_v.unexpected_findings:
            defects.append("UNEXPECTED_FINDINGS")
            repairs.append("INDEPENDENT_CLEAN_CONTROL_EXAMINATION")
        if score_v.families_failed:
            defects.extend("FAILED_FAMILY:"+v for v in score_v.families_failed)
        plans.append(ImprovementPlan(
            score_v.revision, "VALIDATOR", "IMPROVEMENT_REVIEW" if defects else "REVIEW_REQUIRED",
            tuple(defects), tuple(repairs),
        ))
    rows = tuple(sorted(plans, key=lambda p: (p.domain, p.subject)))
    return DarwinReport(forecasts.report_sha256, validators.report_sha256, rows,
                        stable_hash(("darwin-v1", forecasts.report_sha256,
                                     validators.report_sha256, rows)))
