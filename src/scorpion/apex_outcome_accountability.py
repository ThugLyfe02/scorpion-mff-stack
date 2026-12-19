"""Full-intent retrospective paper/model accounting, never order authority."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_decision_accountability import Decision, Protocol, account
from .apex_futures import TICK_CENTS, integer
from .apex_native import NS
from .apex_native_decision_audit import Capture, Model, Path, Replay
from .apex_paper_lifecycle import Audit, Campaign
from .apex_provider_reconcile import Snapshot, compare
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    protocol_sha256: str
    max_snapshot_age_ms: int
    gap_clip_cents: int

    def __post_init__(self) -> None:
        digest(self.protocol_sha256)
        integer(self.max_snapshot_age_ms, 1, 60_000)
        integer(self.gap_clip_cents, 1, 10**9)


@dataclass(frozen=True, slots=True)
class Row:
    intent: str
    root: str
    decision: str
    state: str
    planned_quantity: int
    entered: int
    exited: int
    orders: int
    reservation_timing_state: str
    first_entry_clock_gap_ns: int | None
    modeled: Path
    declared_paper_net_cents: int | None
    paper_minus_model_cents: int | None
    clipped_gap_cents: int | None


@dataclass(frozen=True, slots=True)
class Cohort:
    name: str
    count: int
    known_gap: int
    known_paper_net: int
    clipped_gap_lower_cents: int
    clipped_gap_upper_cents: int


@dataclass(frozen=True, slots=True)
class Report:
    protocol_sha256: str
    policy_sha256: str
    accountability_sha256: str
    comparison_sha256: str
    admission_sha256: str
    rows: tuple[Row, ...]
    cohorts: tuple[Cohort, ...]
    comparison_blockers: tuple[str, ...]
    findings: tuple[str, ...]
    report_sha256: str
    authority: str = "DECLARED_PAPER_OUTCOME_DIAGNOSTICS_ONLY"
    verifies_provider_authentication: bool = False
    establishes_causal_regret: bool = False
    establishes_live_roi: bool = False
    authorizes_orders: bool = False


def evaluate(campaign: Campaign, protocol: Protocol, protocol_seal: Claim,
             policy: Policy, policy_seal: Claim, custodian: TrustKey,
             decisions: tuple[Decision, ...], reviewer: TrustKey, observer: TrustKey,
             audit: Audit, snapshot: Snapshot, snapshot_claim: Claim, audit_claim: Claim,
             capture: Capture, market_key: TrustKey, model: Model, now_ms: int) -> Report:
    integer(now_ms, 1, MAX_MS)
    distinct_keys(custodian, reviewer, observer, market_key)
    pin = stable_hash(protocol)
    if (policy.protocol_sha256 != pin or policy_seal.signed_ms >= campaign.starts_ms
            or protocol.model_sha256 != model.pin
            or not campaign.expires_ms <= snapshot.observed_ms
            <= snapshot_claim.signed_ms <= protocol.deadline_ms <= now_ms
            or capture.claim.signed_ms > protocol.deadline_ms):
        raise ValueError("outcome protocol scope or chronology")
    verify(policy_seal, custodian, "apex-outcome-accountability-policy", "CUSTODIAN",
           stable_hash(policy))
    # Verify every historical decision without depending on declared model outcomes.
    decision_report = account(campaign, protocol, protocol_seal, custodian,
                              decisions, reviewer, (), market_key, now_ms)
    comparison = compare(campaign, audit, snapshot, snapshot_claim, observer, audit_claim,
                         reviewer, snapshot_claim.signed_ms, policy.max_snapshot_age_ms)
    replay = Replay(campaign, model, capture, market_key)
    ds = {d.intent: d for d in decisions}
    disposition = {r.intent: r.disposition for r in decision_report.rows}
    trusted = (comparison.status == "DECLARED_SNAPSHOT_RECONCILED" and not comparison.blockers
               and audit.authority == "PAPER_SHADOW_JOURNAL_ONLY"
               and audit.verifies_venue_connection is False and audit.authorizes_orders is False
               and audit.authorizes_live_activation is False)
    rows: list[Row] = []
    for i in sorted(campaign.intents, key=lambda x: (x.created_ms, x.identity)):
        start = ds[i.identity].claim.signed_ms if i.identity in ds else i.expires_ms
        path = replay.path(i, start, start+protocol.horizon_ms)
        orders = tuple(o for o in audit.orders if o.intent == i.identity)
        fills = tuple(f for f in audit.fills if f.intent == i.identity)
        entered = sum(f.quantity for f in fills if f.leg == "ENTRY")
        exited = sum(f.quantity for f in fills if f.leg == "EXIT")
        net = None
        if (not trusted or any(o.working for o in orders)
                or entered != exited or entered > i.quantity):
            state = "UNRESOLVED"
        elif not entered:
            # An empty complete declared snapshot is not proof of permanent
            # no-fill; this is scoped to the observed cutoff.
            if not orders:
                state = "UNATTEMPTED"
            elif all(o.state == "REJECTED" for o in orders):
                state = "REJECTED_NO_FILL"
            elif all(o.state in ("REJECTED", "CANCELLED") for o in orders):
                state = "TERMINAL_NO_FILL"
            else:
                state = "UNRESOLVED"
            if state != "UNRESOLVED":
                net = 0
        else:
            state = "FULL_ROUND_TRIP" if entered == i.quantity else "PARTIAL_ROUND_TRIP"
            net = -sum(f.side*f.price_ticks*f.quantity*TICK_CENTS[i.root]+f.fee_cents
                       for f in fills)
        gap = net-path.net_cents if net is not None and path.net_cents is not None else None
        clipped = (max(-policy.gap_clip_cents, min(policy.gap_clip_cents, gap))
                   if gap is not None else None)
        entry_orders = [o for o in orders if o.leg == "ENTRY"]
        d = ds.get(i.identity)
        if not entry_orders:
            timing = "NO_ENTRY_RESERVATION"
        elif d is None or d.verdict.disposition != "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW":
            timing = "NO_RECORDED_READY_REVIEW"
        elif any(o.reserved_ms < d.claim.signed_ms for o in entry_orders):
            timing = "RESERVATION_PRECEDES_REVIEW"
        elif any(o.reserved_ms >= d.verdict.expires_ms for o in entry_orders):
            timing = "RESERVATION_AFTER_REVIEW_EXPIRY"
        else:
            timing = "WITHIN_RECORDED_REVIEW_WINDOW"
        entry_fills = [f.executed_ms for f in fills if f.leg == "ENTRY"]
        clock_gap = (min(entry_fills)*NS-path.entry_ns
                     if trusted and entry_fills and path.entry_ns is not None else None)
        rows.append(Row(i.identity, i.root, disposition[i.identity], state, i.quantity,
                        entered, exited, len(orders), timing, clock_gap, path, net, gap, clipped))
    groups: dict[str, list[Row]] = {"ALL": rows}
    for r in rows:
        for group in (f"ROOT:{r.root}", f"DECISION:{r.decision}", f"STATE:{r.state}"):
            groups.setdefault(group, []).append(r)
    cohorts: list[Cohort] = []
    for name, members in sorted(groups.items()):
        values = [r.clipped_gap_cents for r in members if r.clipped_gap_cents is not None]
        width = (len(members)-len(values))*policy.gap_clip_cents
        total = sum(values)
        cohorts.append(Cohort(name, len(members), len(values),
                              sum(r.declared_paper_net_cents is not None for r in members),
                              total-width, total+width))
    findings: list[str] = []
    if not trusted:
        findings.append("RECONCILE_ACCOUNT_SNAPSHOT")
    if any(r.state == "UNRESOLVED" for r in rows):
        findings.append("RESOLVE_NONTERMINAL_OR_UNRECONCILED_INTENTS")
    if any(r.modeled.net_cents is None for r in rows):
        findings.append("REPAIR_MISSING_MODELED_PATHS")
    if any(r.state == "PARTIAL_ROUND_TRIP" for r in rows):
        findings.append("INVESTIGATE_PARTIAL_QUANTITY_DISCREPANCIES")
    if any(r.state in ("REJECTED_NO_FILL", "TERMINAL_NO_FILL") for r in rows):
        findings.append("INVESTIGATE_TERMINAL_NO_FILL_OUTCOMES")
    if any(r.decision != "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW" and r.entered for r in rows):
        findings.append("RECONCILE_ENTRIES_WITHOUT_RECORDED_READY_REVIEW")
    if any(r.reservation_timing_state in ("RESERVATION_PRECEDES_REVIEW",
                                          "RESERVATION_AFTER_REVIEW_EXPIRY") for r in rows):
        findings.append("INVESTIGATE_RESERVATION_REVIEW_CHRONOLOGY")
    values2 = (pin, stable_hash(policy), decision_report.report_sha256, comparison.report_sha256,
               replay.pin, tuple(rows), tuple(cohorts), comparison.blockers, tuple(findings))
    return Report(*values2, stable_hash(("apex-outcome-accountability-v1", values2)))
