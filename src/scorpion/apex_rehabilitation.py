"""Evidence join for research rehabilitation; never lifts execution quarantine."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_forward_challenger import Report as Forward
from .apex_futures import integer
from .apex_loss_experiment import Design
from .apex_loss_experiment import Report as Trial
from .apex_loss_surveillance import Report as Surveillance
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    proposal_sha256: str
    design_sha256: str
    forward_policy_sha256: str
    surveillance_policy_sha256: str
    minimum_candidate_episodes: int
    minimum_reference_episodes: int

    def __post_init__(self) -> None:
        for h in (self.proposal_sha256, self.design_sha256, self.forward_policy_sha256,
                  self.surveillance_policy_sha256):
            digest(h)
        integer(self.minimum_candidate_episodes, 1, 16384)
        integer(self.minimum_reference_episodes, 1, 16384)


@dataclass(frozen=True, slots=True)
class Report:
    policy_sha256: str
    proposal_sha256: str
    trial_sha256: str
    forward_sha256: str
    surveillance_sha256: str
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "REHABILITATION_RESEARCH_REVIEW_ONLY"
    authorizes_quarantine_release: bool = False
    authorizes_strategy_promotion: bool = False
    authorizes_orders: bool = False


def evaluate(p: Policy, seal: Claim, custodian: TrustKey, design: Design,
             trial: Trial, forward: Forward, surveillance: Surveillance,
             trial_start: int) -> Report:
    pin = stable_hash(p)
    verify(seal, custodian, "apex-rehabilitation-policy", "CUSTODIAN", pin)
    if (p.design_sha256 != stable_hash(design) or trial.design_sha256 != p.design_sha256
            or p.proposal_sha256 != design.proposal_sha256
            or p.proposal_sha256 != forward.proposal_sha256
            or p.forward_policy_sha256 != forward.policy_sha256
            or p.surveillance_policy_sha256 != surveillance.policy_sha256
            or trial.archive_sha256 != surveillance.memory_sha256
            or not seal.signed_ms < forward.first_campaign_ms
            <= forward.last_campaign_ms < trial_start
            or set(forward.campaign_sha256s) & {
                c for r in trial.pairs for c in (r.baseline_campaign_sha256,
                                                 r.candidate_campaign_sha256)
            }):
        raise ValueError("rehabilitation evidence separation or scope")
    blockers = set(trial.blockers) | set(forward.blockers)
    strategies = {s.strategy_sha256: s for s in surveillance.strategies}
    candidate = strategies.get(design.candidate_strategy_sha256)
    if candidate is None:
        blockers.add("MISSING_CANDIDATE_SURVEILLANCE")
    else:
        blockers.update(candidate.findings)
    if (sum(r.candidate_episodes for r in trial.pairs) < p.minimum_candidate_episodes
            or sum(r.baseline_episodes for r in trial.pairs) < p.minimum_reference_episodes):
        blockers.add("REHABILITATION_EPISODE_FLOOR")
    fields = (pin, p.proposal_sha256, trial.report_sha256, forward.report_sha256,
              surveillance.report_sha256, tuple(sorted(blockers)),
              "REJECTED" if blockers else "FURTHER_INDEPENDENT_REHABILITATION_REVIEW")
    return Report(*fields, stable_hash(("apex-rehabilitation-v1", fields)))
