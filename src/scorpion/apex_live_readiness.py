"""Live read-only venue readiness, operational evidence and paper track record.

This is deliberately not an activation authority. Evidence hashes and signed
statements do not establish that a provider or operator statement is true.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_loss_memory import Memory, Row
from .apex_venue_types import Policy as VenuePolicy
from .apex_venue_types import Probe, blockers
from .provenance import stable_hash

REQUIREMENTS = (
    ("ACCOUNT_EXECUTION_TERMS", "ACCOUNT_REVIEWER"),
    ("FUTURES_MARGIN_AND_RISK_LIMITS", "ACCOUNT_REVIEWER"),
    ("LIVE_MARKET_DATA_ENTITLEMENT", "MARKET_DATA_REVIEWER"),
    ("DEMO_EXECUTION_AND_FILL_HISTORY", "PAPER_OBSERVER"),
    ("BROKER_RECONCILIATION_DRILL", "PAPER_OBSERVER"),
    ("CANCEL_EXIT_AND_KILL_SWITCH_DRILL", "PAPER_OBSERVER"),
    ("OPERATOR_COVERAGE_AND_ESCALATION", "CUSTODIAN"),
    ("DEPLOYMENT_AND_SECRET_ISOLATION", "CUSTODIAN"),
)


@dataclass(frozen=True, slots=True)
class Policy:
    live_venue_policy_sha256: str
    paper_account_policy_sha256: str
    candidate_strategy_sha256: str
    minimum_campaigns: int
    minimum_episodes: int
    maximum_gross_loss_cents: int
    maximum_drawdown_cents: int
    maximum_evidence_age_ms: int

    def __post_init__(self) -> None:
        for h in (self.live_venue_policy_sha256, self.paper_account_policy_sha256,
                  self.candidate_strategy_sha256):
            digest(h)
        integer(self.minimum_campaigns, 2, 32)
        integer(self.minimum_episodes, 2, 131072)
        integer(self.maximum_gross_loss_cents, 1, 10**12)
        integer(self.maximum_drawdown_cents, 1, 10**12)
        integer(self.maximum_evidence_age_ms, 1, 30*86_400_000)


@dataclass(frozen=True, slots=True)
class Evidence:
    name: str
    evidence_sha256: str
    disposition: str

    def __post_init__(self) -> None:
        if self.name not in dict(REQUIREMENTS):
            raise ValueError("unknown readiness requirement")
        digest(self.evidence_sha256)
        if self.disposition not in ("DECLARED_PASS", "FAILED", "UNVERIFIED"):
            raise ValueError("readiness evidence disposition")


@dataclass(frozen=True, slots=True)
class Requirement:
    name: str
    status: str
    claim_sha256: str | None


@dataclass(frozen=True, slots=True)
class Report:
    policy_sha256: str
    paper_memory_sha256: str
    live_probe_sha256: str
    evaluated_ms: int
    candidate_campaigns: int
    candidate_episodes: int
    candidate_net_cents: int
    candidate_gross_loss_cents: int
    requirements: tuple[Requirement, ...]
    evidence_blockers: tuple[str, ...]
    activation_blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "LIVE_READ_ONLY_READINESS_ASSESSMENT"
    verifies_external_account_history: bool = False
    authorizes_live_orders: bool = False


def evaluate(p: Policy, seal: Claim, venue: VenuePolicy, probe: Probe, probe_claim: Claim,
             paper: Memory, campaign_strategies: tuple[str, ...],
             evidence: tuple[tuple[Evidence, Claim], ...], keys: dict[str, TrustKey],
             now_ms: int) -> Report:
    integer(now_ms, 1, MAX_MS)
    pin = stable_hash(p)
    cu, r, o, m = (keys[k] for k in (seal.key_id, venue.reviewer_key,
                                     venue.observer_key, venue.market_key))
    distinct_keys(cu, r, o, m)
    verify(seal, cu, "apex-live-readiness-policy", "CUSTODIAN", pin)
    verify(probe_claim, o, "apex-venue-observation", "PAPER_OBSERVER", probe.report_sha256)
    if (venue.environment != "LIVE_READ_ONLY" or stable_hash(venue) != p.live_venue_policy_sha256
            or paper.policy_sha256 != p.paper_account_policy_sha256
            or not paper.records or len(campaign_strategies) != len(paper.records)
            or not seal.signed_ms < paper.records[0].starts_ms
            or paper.head_signed_ms > now_ms
            or not probe.observed_ms <= probe_claim.signed_ms <= now_ms):
        raise ValueError("readiness scope")
    issues = set(blockers(venue, probe, now_ms, flat=True))
    rows: list[Row] = []
    campaigns = 0
    for owner, record in zip(campaign_strategies, paper.records, strict=True):
        if any(row.strategy_sha256 != owner for row in record.rows):
            raise ValueError("paper strategy roster differs")
        if owner == p.candidate_strategy_sha256:
            campaigns += 1
            rows.extend(record.rows)
    net = sum(row.episode.net_cents for row in rows)
    gross = -sum(min(0, row.episode.net_cents) for row in rows)
    if campaigns < p.minimum_campaigns or len(rows) < p.minimum_episodes:
        issues.add("INSUFFICIENT_PAPER_TRACK_RECORD")
    if net <= 0:
        issues.add("NONPOSITIVE_OBSERVED_PAPER_NET")
    if (paper.gross_loss_cents >= p.maximum_gross_loss_cents
            or paper.maximum_grouped_drawdown_cents >= p.maximum_drawdown_cents):
        issues.add("PAPER_LOSS_BUDGET_BREACH")
    if p.candidate_strategy_sha256 in paper.quarantined_strategies:
        issues.add("CANDIDATE_QUARANTINED")
    proofs = {e.name: (e, claim) for e, claim in evidence}
    if len(proofs) != len(evidence):
        raise ValueError("duplicate readiness evidence")
    roles = {k.role: k for k in (cu, r, o, m)}
    results = []
    for name, role in REQUIREMENTS:
        pair = proofs.get(name)
        if pair is None:
            results.append(Requirement(name, "MISSING", None))
            issues.add("MISSING_"+name)
            continue
        ev, claim = pair
        verify(claim, roles[role], "apex-live-readiness-evidence", role,
               stable_hash((pin, paper.report_sha256, probe.report_sha256, ev)))
        if (not max(paper.head_signed_ms, probe.observed_ms) <= claim.signed_ms <= now_ms
                or now_ms-claim.signed_ms > p.maximum_evidence_age_ms):
            issues.add("STALE_"+name)
            status = "STALE"
        else:
            status = ev.disposition
            if status != "DECLARED_PASS":
                issues.add("UNRESOLVED_"+name)
        results.append(Requirement(name, status, stable_hash(claim)))
    activation = ("LIVE_ORDER_TRANSPORT_NOT_IMPLEMENTED",
                  "EXTERNAL_HISTORY_AND_RISK_ATTESTATIONS_REQUIRE_OPERATOR_VERIFICATION",
                  "NO_LIVE_ACTIVATION_AUTHORITY")
    fields = (pin, paper.report_sha256, probe.report_sha256, now_ms, campaigns, len(rows),
              net, gross, tuple(results), tuple(sorted(issues)), activation)
    return Report(*fields, stable_hash(("apex-live-readiness-v1", fields)))
