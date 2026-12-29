"""Independent, monotone research retirement decision; never controls a venue."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_surveillance import MonitorReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Review:
    strategy_sha256: str
    campaign_sha256: str
    monitor_sha256: str
    prior_sha256: str
    decision: str
    decided_ms: int

    def __post_init__(self) -> None:
        for value in (self.strategy_sha256, self.campaign_sha256,
                      self.monitor_sha256, self.prior_sha256):
            digest(value)
        if self.decision not in ("DEFER", "QUARANTINE", "RETIRE"):
            raise ValueError("no promotion or reinstatement decision")
        integer(self.decided_ms, 1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Retirement:
    strategy_sha256: str
    campaign_sha256: str
    monitor_sha256: str
    review_sha256: str
    decided_ms: int
    disposition: str
    report_sha256: str
    authority: str = "RESEARCH_RETIREMENT_RECORD_ONLY"
    authorizes_orders: bool = False
    authorizes_venue_suspension: bool = False
    authorizes_reinstatement: bool = False


GENESIS = "0"*64


def decide(review: Review, monitor: MonitorReport, prior: Retirement | None,
           monitoring_claim: Claim, observer: TrustKey, decision_claim: Claim,
           reviewer: TrustKey) -> Retirement:
    distinct_keys(observer, reviewer)
    material = (monitor.campaign_sha256, monitor.evidence_sha256, monitor.reviewed_ms,
                monitor.points, monitor.overdue_sessions, monitor.first_alert, monitor.disposition)
    if (monitor.report_sha256 != stable_hash(("apex-surveillance-v1", material))
            or review.campaign_sha256 != monitor.campaign_sha256
            or review.monitor_sha256 != monitor.report_sha256):
        raise ValueError("retirement monitor binding")
    verify(monitoring_claim, observer, "apex-retirement-monitor", "PAPER_OBSERVER",
           stable_hash((review.strategy_sha256, monitor.report_sha256)))
    verify(decision_claim, reviewer, "apex-retirement-review", "ACCOUNT_REVIEWER",
           stable_hash(review))
    if not monitor.reviewed_ms <= monitoring_claim.signed_ms <= review.decided_ms == (
        decision_claim.signed_ms
    ):
        raise ValueError("retirement chronology")
    if prior is None:
        if review.prior_sha256 != GENESIS:
            raise ValueError("missing prior decision")
    else:
        previous = (prior.strategy_sha256, prior.campaign_sha256, prior.monitor_sha256,
                    prior.review_sha256, prior.decided_ms, prior.disposition)
        if (prior.report_sha256 != stable_hash(("apex-retirement-v1", previous))
                or review.prior_sha256 != prior.report_sha256
                or prior.strategy_sha256 != review.strategy_sha256
                or review.decided_ms <= prior.decided_ms):
            raise ValueError("retirement chain")
        rank = {"DEFER": 0, "QUARANTINE": 1, "RETIRE": 2}
        if rank[review.decision] < rank[prior.disposition]:
            raise ValueError("retirement cannot be reversed")
    if (monitor.disposition == "SUSPENSION_REVIEW_REQUESTED" and review.decision == "DEFER"):
        raise ValueError("alert requires quarantine or retirement review")
    values = (review.strategy_sha256, review.campaign_sha256, monitor.report_sha256,
              stable_hash((review, monitoring_claim, decision_claim)), review.decided_ms,
              review.decision)
    return Retirement(*values, stable_hash(("apex-retirement-v1", values)))
