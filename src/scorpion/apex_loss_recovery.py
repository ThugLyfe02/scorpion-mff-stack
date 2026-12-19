"""Post-loss PAPER discipline; no loss-chasing, profit target or venue authority."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_decision_accountability import READY, _validate_verdict
from .apex_economic_witness import Witness
from .apex_entry_verdict import Verdict
from .apex_futures import TICK_CENTS, identifier, integer
from .apex_paper_lifecycle import Audit, Campaign
from .apex_portfolio_guard import Shock
from .apex_provider_reconcile import Snapshot, compare
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    campaign_sha256: str
    incident_reviewer_key: str
    base_micro: int
    base_stress_cents: int
    gross_loss_limit_cents: int
    drawdown_limit_cents: int
    single_loss_limit_cents: int
    max_loss_streak: int
    reduction_bps_by_loss: tuple[int, ...]
    cooldown_ms: int
    max_snapshot_age_ms: int
    max_review_age_ms: int
    shocks: tuple[Shock, ...]
    friction_ticks: int

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        identifier(self.incident_reviewer_key)
        integer(self.base_micro, 1, 10000)
        for v in (self.base_stress_cents, self.gross_loss_limit_cents,
                  self.drawdown_limit_cents, self.single_loss_limit_cents):
            integer(v, 1, 10**12)
        integer(self.max_loss_streak, 1, 512)
        integer(self.cooldown_ms, 1, 86_400_000)
        integer(self.max_snapshot_age_ms, 1, 60_000)
        integer(self.max_review_age_ms, 1, 86_400_000)
        integer(self.friction_ticks, 0, 1000)
        if (not 2 <= len(self.reduction_bps_by_loss) <= 32
                or self.reduction_bps_by_loss[0] != 10000
                or self.reduction_bps_by_loss[1] >= 10000
                or self.reduction_bps_by_loss[-1] != 0
                or any(a < b for a, b in zip(self.reduction_bps_by_loss,
                                             self.reduction_bps_by_loss[1:], strict=False))):
            raise ValueError("monotone loss reduction schedule")
        for v in self.reduction_bps_by_loss:
            integer(v, 0, 10000)
        if (not 4 <= len(self.shocks) <= 32
                or len({s.name for s in self.shocks}) != len(self.shocks)
                or {(s.nq_ticks > 0, s.es_ticks > 0) for s in self.shocks
                    if s.nq_ticks and s.es_ticks} !=
                {(False, False), (True, True), (False, True), (True, False)}):
            raise ValueError("joint directional shock roster")


@dataclass(frozen=True, slots=True)
class Episode:
    intent: str
    signal: str
    root: str
    first_fill_id: str
    last_fill_id: str
    closed_observed_ms: int
    entered: int
    peak_quantity: int
    net_cents: int


@dataclass(frozen=True, slots=True)
class Incident:
    loss_set_sha256: str
    evidence_sha256: str
    disposition: str

    def __post_init__(self) -> None:
        digest(self.loss_set_sha256)
        digest(self.evidence_sha256)
        if self.disposition not in ("REVIEWED_NO_DECLARED_CONTROL_FAILURE",
                                    "CONTROL_FAILURE", "UNRESOLVED"):
            raise ValueError("incident disposition")


@dataclass(frozen=True, slots=True)
class Report:
    campaign_sha256: str
    policy_sha256: str
    audit_sha256: str
    comparison_sha256: str
    witness_sha256: str
    evidence_sha256: str
    intent_sha256: str
    evaluated_ms: int
    expires_ms: int
    episodes: tuple[Episode, ...]
    loss_set_sha256: str
    loss_count: int
    gross_loss_cents: int
    net_closed_cents: int
    peak_closed_cents: int
    maximum_grouped_closed_drawdown_cents: int
    current_closed_drawdown_cents: int
    underwater_since_ms: int | None
    observed_recovery_durations_ms: tuple[int, ...]
    maximum_loss_streak: int
    last_loss_ms: int | None
    next_review_not_before_ms: int | None
    micro_ceiling: int
    stress_ceiling_cents: int
    proposed_micro: int
    proposed_worst_stress_cents: int
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "POST_LOSS_SUPERVISED_PAPER_REVIEW_ONLY"
    establishes_intraday_loss_bound: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def episodes(c: Campaign, audit: Audit) -> tuple[tuple[Episode, ...], bool]:
    """Flat-to-flat episodes, so re-entry cannot wash out an earlier loss."""
    im = {i.identity: i for i in c.intents}
    positions = dict.fromkeys(im, 0)
    cash = dict.fromkeys(im, 0)
    entered = dict.fromkeys(im, 0)
    peaks = dict.fromkeys(im, 0)
    first: dict[str, str] = {}
    result = []
    for f in audit.fills:
        i = im[f.intent]
        if f.side != i.side*(1 if f.leg == "ENTRY" else -1):
            raise ValueError("fill direction")
        if f.leg == "ENTRY":
            if not positions[i.identity]:
                first[i.identity] = f.fill_id
            positions[i.identity] += f.quantity
            entered[i.identity] += f.quantity
            peaks[i.identity] = max(peaks[i.identity], positions[i.identity])
        else:
            positions[i.identity] -= f.quantity
        if positions[i.identity] < 0:
            raise ValueError("negative episode position")
        cash[i.identity] -= f.side*f.price_ticks*TICK_CENTS[i.root]*f.quantity+f.fee_cents
        if positions[i.identity] == 0:
            result.append(Episode(i.identity, i.signal, i.root, first.pop(i.identity),
                                  f.fill_id, f.received_ms, entered[i.identity], peaks[i.identity],
                                  cash[i.identity]))
            entered[i.identity] = cash[i.identity] = peaks[i.identity] = 0
    return tuple(sorted(result, key=lambda e: (e.closed_observed_ms, e.first_fill_id))), any(
        positions.values())


def summarize(rows: tuple[Episode, ...]) -> tuple[int, int, int, int, int, int]:
    """Loss-first tied-clock accounting, with no offset to gross-loss budget."""
    gross_loss = equity = peak = worst = streak = max_streak = 0
    for _, tied in groupby(rows, key=lambda x: x.closed_observed_ms):
        group = tuple(tied)
        losses = [x.net_cents for x in group if x.net_cents < 0]
        gains = sum(x.net_cents for x in group if x.net_cents > 0)
        gross_loss -= sum(losses)
        equity += sum(losses)
        worst = max(worst, peak-equity)
        equity += gains
        peak = max(peak, equity)
        if losses:
            streak += len(losses)
            max_streak = max(max_streak, streak)
        elif gains:
            streak = 0
    return gross_loss, equity, peak, worst, max_streak, sum(r.net_cents < 0 for r in rows)



def recovery_clock(rows: tuple[Episode, ...]) -> tuple[int, int | None, tuple[int, ...]]:
    """Descriptive closed-equity recovery durations, never a deadline or target."""
    equity = peak = 0
    since: int | None = None
    durations = []
    for ms, tied in groupby(rows, key=lambda x: x.closed_observed_ms):
        group = tuple(tied)
        equity += sum(r.net_cents for r in group if r.net_cents < 0)
        if equity < peak and since is None:
            since = ms
        equity += sum(r.net_cents for r in group if r.net_cents > 0)
        if equity >= peak:
            if since is not None:
                durations.append(ms-since)
                since = None
            peak = equity
    return peak-equity, since, tuple(durations)

def assess(c: Campaign, p: Policy, seal: Claim, audit: Audit, snapshot: Snapshot,
           snapshot_claim: Claim, audit_claim: Claim, witness: Witness, verdict: Verdict,
           intent_id: str, source_received_ms: int, incident: Incident | None,
           incident_claim: Claim | None, keys: dict[str, TrustKey], now_ms: int) -> Report:
    integer(now_ms, 1, MAX_MS)
    integer(source_received_ms, 1, now_ms)
    _validate_verdict(verdict)
    i = next((x for x in c.intents if x.identity == intent_id), None)
    if i is None:
        raise ValueError("intent required")
    cu, account, observer, researcher = (keys[k] for k in
        (seal.key_id, audit_claim.key_id, snapshot_claim.key_id, p.incident_reviewer_key))
    distinct_keys(cu, account, observer, researcher)
    pin = stable_hash(p)
    verify(seal, cu, "apex-post-loss-policy", "CUSTODIAN", pin)
    cv = (witness.dossier_sha256, witness.history_sha256, witness.evidence_sha256,
          witness.cohort, witness.evaluated_ms, witness.expires_ms, witness.adjusted_score_cents,
          witness.blockers, witness.disposition)
    if (p.campaign_sha256 != stable_hash(c) or p.base_micro > c.max_gross_micro
            or not seal.signed_ms < c.starts_ms
            or not source_received_ms <= i.created_ms <= now_ms
            or witness.report_sha256 != stable_hash(("apex-economic-witness-v1", cv))
            or witness.evaluated_ms != now_ms or verdict.evaluated_ms != now_ms
            or verdict.intent_sha256 != stable_hash(i) or verdict.campaign_sha256 != stable_hash(c)
            or verdict.audit_sha256 != audit.report_sha256):
        raise ValueError("post-loss scope or chronology")
    comparison = compare(c, audit, snapshot, snapshot_claim, observer, audit_claim, account,
                         now_ms, p.max_snapshot_age_ms)
    if comparison.report_sha256 != verdict.comparison_sha256:
        # Wave XIX can use a stricter freshness threshold, but a differing
        # blocker set must not silently pass this additional gate.
        raise ValueError("post-loss comparison differs from entry review")
    blockers = set(comparison.blockers)
    trusted = not blockers and comparison.status == "DECLARED_SNAPSHOT_RECONCILED"
    rows, opened = episodes(c, audit) if trusted else ((), False)
    if not trusted:
        blockers.add("LOSS_HISTORY_UNRECONCILED")
    if (opened or audit.open_micro or audit.reserved_entry_micro
            or any(o.working for o in audit.orders)):
        blockers.add("UNRESOLVED_EXPOSURE_OR_ORDERS")
    if snapshot.positions or snapshot.working:
        blockers.add("ACCOUNT_NOT_FLAT")
    gross, net, peak, drawdown, streak, count = summarize(rows)
    current_dd, underwater_since, durations = recovery_clock(rows)
    loss_rows = tuple(r for r in rows if r.net_cents < 0)
    loss_pin = stable_hash((p.campaign_sha256, loss_rows))
    last = max((r.closed_observed_ms for r in loss_rows), default=None)
    next_ms = last+p.cooldown_ms if last is not None else None
    if last is not None:
        if next_ms is not None and now_ms < next_ms:
            blockers.add("POST_LOSS_COOLDOWN")
        if source_received_ms <= last or i.signal in {r.signal for r in loss_rows}:
            blockers.add("SIGNAL_NOT_NEW_AFTER_LOSS")
        if incident is None or incident_claim is None:
            blockers.add("POST_LOSS_INCIDENT_REVIEW_MISSING")
        else:
            verify(incident_claim, researcher, "apex-post-loss-incident", "RESEARCHER",
                   stable_hash((pin, incident)))
            if (incident.loss_set_sha256 != loss_pin
                    or not last <= incident_claim.signed_ms <= now_ms
                    or now_ms-incident_claim.signed_ms > p.max_review_age_ms):
                blockers.add("POST_LOSS_INCIDENT_REVIEW_STALE_OR_WRONG_ROSTER")
            if incident.disposition != "REVIEWED_NO_DECLARED_CONTROL_FAILURE":
                blockers.add("POST_LOSS_CONTROL_FAILURE_OR_UNRESOLVED")
    elif incident is not None or incident_claim is not None:
        raise ValueError("incident without reconciled loss roster")
    scale = p.reduction_bps_by_loss[min(count, len(p.reduction_bps_by_loss)-1)]
    im = {x.identity: x for x in c.intents}
    # Apply the haircut to the smaller of the sealed baseline and the
    # smallest previous losing episode's peak exposure/stress. Wins never
    # replenish these ceilings; scaling up is not a recovery action.
    def shock_loss(root: str, side: int, quantity: int) -> int:
        return max(quantity*TICK_CENTS[root]*(
            max(0, -side*(s.nq_ticks if root in ("NQ", "MNQ") else s.es_ticks))
            +p.friction_ticks) for s in p.shocks)

    base_micro = min((p.base_micro, *(r.peak_quantity*(1 if r.root.startswith("M") else 10)
                                     for r in loss_rows)))
    base_stress = min((p.base_stress_cents, *(shock_loss(r.root, im[r.intent].side,
                                                       r.peak_quantity) for r in loss_rows)))
    micro = base_micro*scale//10000 if trusted else 0
    stress = max(0, min(base_stress*scale//10000,
                        p.gross_loss_limit_cents-gross,
                        p.drawdown_limit_cents-drawdown)) if trusted else 0
    if (gross >= p.gross_loss_limit_cents or drawdown >= p.drawdown_limit_cents
            or streak >= p.max_loss_streak
            or any(-r.net_cents >= p.single_loss_limit_cents for r in loss_rows)
            or not micro or not stress):
        blockers.add("CAMPAIGN_LOSS_BUDGET_EXHAUSTED")
        micro = stress = 0
    proposed_micro = i.quantity*(1 if i.root.startswith("M") else 10)
    proposed_stress = shock_loss(i.root, i.side, i.quantity)
    if any(order.leg == "ENTRY" and order.intent == i.identity for order in audit.orders):
        blockers.add("INTENT_ALREADY_ATTEMPTED")
    if proposed_micro > micro or proposed_stress > stress:
        blockers.add("PROPOSAL_EXCEEDS_REDUCED_RISK_CEILING")
    if (witness.disposition != "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW"
            or witness.blockers or witness.authorizes_orders or witness.authorizes_live_activation
            or verdict.disposition != READY or verdict.blockers):
        blockers.add("ECONOMIC_OR_ENTRY_REVIEW_BLOCKED")
    expires = min(witness.expires_ms, verdict.expires_ms, c.expires_ms, i.expires_ms,
                  snapshot.observed_ms+p.max_snapshot_age_ms+1)
    if incident_claim is not None:
        expires = min(expires, incident_claim.signed_ms+p.max_review_age_ms+1)
    if expires <= now_ms:
        blockers.add("POST_LOSS_REVIEW_EXPIRED")
    evidence = stable_hash((seal, snapshot_claim, audit_claim, incident, incident_claim))
    values = (stable_hash(c), pin, audit.report_sha256, comparison.report_sha256,
              witness.report_sha256, evidence, stable_hash(i), now_ms, expires, rows,
              loss_pin, count, gross, net, peak, drawdown, current_dd, underwater_since, durations,
              streak, last, next_ms, micro, stress,
              proposed_micro, proposed_stress, tuple(sorted(blockers)),
              "ABSTAIN" if blockers else "POST_LOSS_PAPER_REVIEW_READY")
    return Report(*values, stable_hash(("apex-post-loss-review-v1", values)))
