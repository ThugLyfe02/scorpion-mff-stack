"""Bind retrospective research to an expiring human-supervised PAPER review.

No strategy promotion, actionable live signal, reservation or brokerage transport.
Historical forecast accuracy is not expected return or proof of trading edge.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_decision_accountability import READY, _validate_verdict
from .apex_entry_verdict import Qualification, Verdict
from .apex_futures import integer
from .apex_native_decision_audit import SCALE, CalibrationProtocol
from .apex_paper_lifecycle import Campaign
from .apex_replication_audit import Report
from .apex_transfer import Rational
from .provenance import stable_hash

REFRESHABLE = frozenset(("QUOTE_NOT_CURRENT", "STALE_SOURCE_REVIEW", "SPREAD_LIMIT",
                         "DISPLAYED_DEPTH_SHORTFALL", "CROSS_AND_FEE_LIMIT",
                         "REFERENCE_DISPLACEMENT_LIMIT"))


@dataclass(frozen=True, slots=True)
class ReviewPolicy:
    strategy_sha256: str
    seal_sha256: str
    challenge_sha256: str
    max_history_age_ms: int
    min_intents: int
    min_components: int
    min_root_side_intents: int
    max_excess_brier_ppm: int

    def __post_init__(self) -> None:
        for pin in (self.strategy_sha256, self.seal_sha256, self.challenge_sha256):
            digest(pin)
        integer(self.max_history_age_ms, 1, 365*86_400_000)
        for n in (self.min_intents, self.min_components, self.min_root_side_intents):
            integer(n, 2, 512)
        integer(self.max_excess_brier_ppm, -1_000_000, 0)


@dataclass(frozen=True, slots=True)
class Dossier:
    campaign_sha256: str
    intent_sha256: str
    research_sha256: str
    verdict_sha256: str
    policy_sha256: str
    evaluated_ms: int
    expires_ms: int
    historical_intents: int
    historical_components: int
    matched_root_side_intents: int
    root_side_excess_upper: Rational | None
    research_blockers: tuple[str, ...]
    current_blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "HUMAN_SUPERVISED_PAPER_REVIEW_ONLY"
    establishes_expected_profit: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def coordinate(current: Campaign, intent_id: str, qualification: Qualification, verdict: Verdict,
               historical: Campaign, calibration: CalibrationProtocol, report: Report,
               policy: ReviewPolicy, seal: Claim, custodian: TrustKey,
               source_received_ms: int, now_ms: int) -> Dossier:
    """Accept only a previously reconstructed research report and current verdict."""
    integer(now_ms, 1, MAX_MS)
    integer(source_received_ms, 1, now_ms)
    intent = next((i for i in current.intents if i.identity == intent_id), None)
    if intent is None:
        raise ValueError("intent required")
    _validate_verdict(verdict)
    if (current.environment != "PAPER" or historical.environment != "PAPER"
            or current.strategy_sha256 != historical.strategy_sha256
            or current.strategy_sha256 != policy.strategy_sha256
            or current.seal_sha256 != historical.seal_sha256
            or current.seal_sha256 != policy.seal_sha256
            or report.challenge_sha256 != policy.challenge_sha256
            or qualification.evidence_sha256 != report.report_sha256
            or qualification.strategy_sha256 != current.strategy_sha256
            or qualification.seal_sha256 != current.seal_sha256
            or calibration.campaign_sha256 != stable_hash(historical)
            or verdict.campaign_sha256 != stable_hash(current)
            or verdict.intent_sha256 != stable_hash(intent)
            or verdict.evaluated_ms != now_ms
            or not source_received_ms <= intent.created_ms
            or not seal.signed_ms < historical.starts_ms
            or not historical.expires_ms <= calibration.deadline_ms < current.starts_ms
            or not calibration.deadline_ms < source_received_ms
            or {i.signal for i in historical.intents} & {i.signal for i in current.intents}):
        raise ValueError("research and current review scope or chronology")
    pin = stable_hash(policy)
    verify(seal, custodian, "apex-paper-review-policy", "CUSTODIAN", pin)
    values = (report.challenge_sha256, report.primary_calibration_sha256,
              report.secondary_calibration_sha256, report.rows, report.cohorts,
              report.duplicate_records, report.shared_export_hashes, report.mismatched_cells,
              report.unavailable_cells, report.unstable_labels, report.leave_one_component_out_upper,
              report.late_minus_early_lower, report.late_minus_early_upper, report.findings)
    if (report.report_sha256 != stable_hash(("apex-replication-audit-v1", values))
            or report.authority != "DESCRIPTIVE_RESEARCH_ONLY"
            or any(v is not False for v in (report.proves_capture_independence,
                   report.establishes_expected_profit, report.authorizes_promotion,
                   report.authorizes_orders))):
        raise ValueError("invalid research report")
    expected = {i.identity for i in historical.intents}
    if len(report.rows) != len(expected) or {r.intent for r in report.rows} != expected:
        raise ValueError("historical roster")
    roots = {i.identity: (i.root, i.side) for i in historical.intents}
    if any((r.root, r.side) != roots[r.intent] for r in report.rows):
        raise ValueError("historical row scope")
    blockers: set[str] = set()
    if now_ms-calibration.deadline_ms > policy.max_history_age_ms:
        blockers.add("HISTORICAL_EVIDENCE_STALE")
    if report.duplicate_records or report.shared_export_hashes:
        blockers.add("SHARED_CAPTURE_PROVENANCE")
    if report.mismatched_cells or report.unavailable_cells or report.unstable_labels:
        blockers.add("REPLICATION_OR_STRESS_UNRESOLVED")
    if any(r.probability_bps is None for r in report.rows):
        blockers.add("HISTORICAL_FORECAST_MISSING")
    if len(report.rows) < policy.min_intents:
        blockers.add("HISTORICAL_ROSTER_TOO_SMALL")
    components = len({r.component for r in report.rows})
    if components < policy.min_components:
        blockers.add("INSUFFICIENT_NONOVERLAPPING_COMPONENTS")
    if report.leave_one_component_out_upper is None:
        blockers.add("COMPONENT_DELETION_UNAVAILABLE")
    threshold = Fraction(policy.max_excess_brier_ppm, 1_000_000)
    loo = report.leave_one_component_out_upper
    if loo is not None and Fraction(loo.numerator, loo.denominator) >= threshold:
        blockers.add("COMPONENT_DELETION_SCORE_NOT_BELOW_LIMIT")
    if report.late_minus_early_upper is None:
        blockers.add("TEMPORAL_CHALLENGE_UNAVAILABLE")
    elif report.late_minus_early_upper.numerator > 0:
        blockers.add("POSSIBLE_TEMPORAL_SCORE_DEGRADATION")
    matched = [r for r in report.rows if (r.root, r.side) == (intent.root, intent.side)]
    if len(matched) < policy.min_root_side_intents:
        blockers.add("MATCHED_ROOT_SIDE_SAMPLE_TOO_SMALL")
    upper: Rational | None = None
    if matched:
        excess = Fraction(sum(r.excess_upper for r in matched), len(matched)*SCALE**2)
        upper = Rational.of(excess)
        if excess >= threshold:
            blockers.add("MATCHED_FORECAST_SCORE_NOT_BELOW_LIMIT")
    current_blockers = set(verdict.blockers)
    expires = min(verdict.expires_ms, qualification.expires_ms,
                  calibration.deadline_ms+policy.max_history_age_ms+1)
    if expires <= now_ms and not current_blockers:
        current_blockers.add("REVIEW_WINDOW_EXPIRED")
    if qualification.status != "PAPER_REVIEW_QUALIFIED":
        current_blockers.add("STRATEGY_QUALIFICATION_BLOCKED")
    if blockers or current_blockers-REFRESHABLE:
        disposition = "ABSTAIN"
    elif current_blockers:
        disposition = "REFRESH_EVIDENCE"
    elif verdict.disposition == READY:
        disposition = "PAPER_CANDIDATE_FOR_HUMAN_REVIEW"
    else:
        disposition = "ABSTAIN"
    result = (stable_hash(current), stable_hash(intent), report.report_sha256,
              verdict.report_sha256, pin, now_ms, expires, len(report.rows), components,
              len(matched), upper, tuple(sorted(blockers)), tuple(sorted(current_blockers)),
              disposition)
    return Dossier(*result, stable_hash(("apex-paper-review-dossier-v1", result)))
