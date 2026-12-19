"""Join an independently reviewed historical tournament and prior paper dossier.

This is a missing-evidence register for human escalation, never live clearance.
Signed claims are not verification of venue connectivity or account controls.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, distinct_keys, verify
from .apex_campaign_dossier import Dossier
from .apex_futures import integer
from .apex_opportunity_tournament import Protocol, Report
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    minimum_windows: int
    minimum_selected_windows: int
    minimum_clipped_net_cents: int
    maximum_clipped_regret_cents: int
    minimum_paper_round_trips: int
    maximum_paper_drawdown_cents: int
    max_paper_review_age_ms: int

    def __post_init__(self) -> None:
        integer(self.minimum_windows, 2, 64)
        integer(self.minimum_selected_windows, 1, self.minimum_windows)
        integer(self.minimum_clipped_net_cents, 1, 10**10)
        integer(self.maximum_clipped_regret_cents, 0, 10**10)
        integer(self.minimum_paper_round_trips, 1, 512)
        integer(self.maximum_paper_drawdown_cents, 1, 10**10)
        integer(self.max_paper_review_age_ms, 1, 365*86_400_000)


@dataclass(frozen=True, slots=True)
class Admission:
    tournament_sha256: str
    paper_dossier_sha256: str
    policy_sha256: str
    evidence_sha256: str
    selected_windows: int
    worst_clipped_net_lower_cents: int | None
    worst_clipped_regret_upper_cents: int | None
    blockers: tuple[str, ...]
    independent_live_requirements: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "INDEPENDENT_HUMAN_EVIDENCE_REVIEW_ONLY"
    verifies_authenticated_broker: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def assess(c: Campaign, protocol: Protocol, report: Report, prior: Campaign,
           paper: Dossier, policy: Policy, seal: Claim, research_review: Claim,
           paper_review: Claim, keys: dict[str, TrustKey], now_ms: int) -> Admission:
    integer(now_ms, protocol.deadline_ms, MAX_MS)
    custodian, research, account = (keys[x.key_id] for x in (seal, research_review, paper_review))
    # Readiness reviews must not merely reuse the research tournament producers.
    sources = (keys[k] for k in (protocol.forecaster_key, protocol.burden_key,
                                 protocol.qualification_key, protocol.capture_key))
    distinct_keys(custodian, research, account, *sources)
    pin = stable_hash((stable_hash(c), stable_hash(protocol), stable_hash(prior), policy))
    verify(seal, custodian, "apex-opportunity-admission-policy", "CUSTODIAN", pin)
    verify(research_review, research, "apex-opportunity-admission-research", "RESEARCHER",
           stable_hash((pin, report.report_sha256)))
    verify(paper_review, account, "apex-opportunity-admission-paper", "ACCOUNT_REVIEWER",
           stable_hash((pin, paper.report_sha256)))
    rv = (report.protocol_sha256, report.evidence_sha256, report.admission_sha256s, report.windows)
    pv = (paper.campaign_sha256, paper.policy_sha256, paper.paper_sha256,
          paper.comparison_sha256, paper.evaluated_ms, paper.completed_intents,
          paper.observation_duration_ms, paper.sampled_drawdown_cents, paper.blockers)
    if (report.report_sha256 != stable_hash(("apex-opportunity-tournament-v1", rv))
            or paper.report_sha256 != stable_hash(("apex-campaign-dossier-v1", pv))
            or report.protocol_sha256 != stable_hash(protocol)
            or protocol.campaign_sha256 != stable_hash(c)
            or paper.campaign_sha256 != stable_hash(prior)
            or (prior.strategy_sha256, prior.seal_sha256, prior.account, prior.venue)
            != (c.strategy_sha256, c.seal_sha256, c.account, c.venue)
            or prior.identity == c.identity
            or not prior.expires_ms <= paper.evaluated_ms <= paper_review.signed_ms
            < c.starts_ms
            or not seal.signed_ms <= paper_review.signed_ms
            or not protocol.deadline_ms <= research_review.signed_ms <= now_ms):
        raise ValueError("independent admission scope or chronology")
    integer(paper.completed_intents, 0, len(prior.intents))
    integer(paper.observation_duration_ms, 0, prior.expires_ms-prior.starts_ms)
    if paper.sampled_drawdown_cents is not None:
        integer(paper.sampled_drawdown_cents, 0, 10**12)
    blockers = set()
    if paper.blockers or paper.completed_intents < policy.minimum_paper_round_trips:
        blockers.add("PRIOR_PAPER_DOSSIER_BLOCKED_OR_INSUFFICIENT")
    if (paper.sampled_drawdown_cents is None
            or paper.sampled_drawdown_cents > policy.maximum_paper_drawdown_cents):
        blockers.add("PRIOR_PAPER_DRAWDOWN_UNKNOWN_OR_EXCESSIVE")
    if c.starts_ms-paper.evaluated_ms > policy.max_paper_review_age_ms:
        blockers.add("PRIOR_PAPER_REVIEW_STALE_AT_CAMPAIGN_START")
    if tuple(r.identity for r in report.windows) != tuple(w.identity for w in protocol.windows):
        raise ValueError("tournament window roster")
    selected = sum(bool(w.chosen) for w in report.windows)
    if len(report.windows) < policy.minimum_windows or selected < policy.minimum_selected_windows:
        blockers.add("INSUFFICIENT_DECISION_WINDOWS")
    grid = {(s, f) for s in protocol.stress_ticks for f in protocol.extra_fee_cents}
    totals = dict.fromkeys(grid, 0)
    regret = dict.fromkeys(grid, 0)
    complete = True
    for w in report.windows:
        if w.blockers:
            blockers.add("DECISION_EVIDENCE_BLOCKED")
        if any(cell.net_cents is None for cell in w.cells):
            blockers.add("UNRESOLVED_REPLAY_CELLS")
        cells = {(s.stress_ticks, s.extra_fee_cents): s for s in w.scenarios}
        if set(cells) != grid or len(cells) != len(w.scenarios):
            complete = False
            continue
        for g, s in cells.items():
            totals[g] += s.chosen_lower
            regret[g] += s.regret_upper
    net = min(totals.values()) if complete else None
    upper = max(regret.values()) if complete else None
    if net is None or net < policy.minimum_clipped_net_cents:
        blockers.add("CLIPPED_NET_FLOOR_NOT_MET")
    if upper is None or upper > policy.maximum_clipped_regret_cents:
        blockers.add("CLIPPED_REGRET_LIMIT_NOT_MET")
    live = ("AUTHENTICATED_BROKER_TRANSPORT_AND_ACCOUNT_ENTITLEMENTS",
            "INDEPENDENT_MARKET_DATA_ENTITLEMENT_AND_CAPTURE_VALIDATION",
            "ACCOUNT_SPECIFIC_REAL_CAPITAL_RISK_APPROVAL",
            "EXTERNAL_KILL_SWITCH_AND_FAILURE_RECOVERY_REHEARSAL",
            "OUT_OF_SAMPLE_ECONOMIC_VALIDATION_AND_OPERATOR_AUTHORIZATION")
    values = (report.report_sha256, paper.report_sha256, stable_hash(policy),
              stable_hash((seal, research_review, paper_review)), selected, net, upper,
              tuple(sorted(blockers)), live, "BLOCKED" if blockers
              else "EVIDENCE_READY_FOR_INDEPENDENT_HUMAN_REVIEW_NOT_LIVE")
    return Admission(*values, stable_hash(("apex-opportunity-admission-v1", values)))
