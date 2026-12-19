"""Protected APEX entry admission: account memory, intraday equity and review join."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_gate_types import Enrolled, Ticket
from .apex_loss_memory import Guard, Memory, Policy, guard
from .apex_loss_recovery import Report
from .apex_online_drawdown import Report as MarkReport
from .apex_paper_lifecycle import Audit, Campaign, Event
from .provenance import stable_hash


def scope(enrolled: Enrolled, campaign: Campaign, p: Policy, archive_pin: str,
          memory: Memory) -> None:
    e = enrolled.policy
    index = len(memory.records)
    if (e.account_policy_sha256 != stable_hash(p)
            or e.archive_binding_sha256 != archive_pin
            or e.archive_head_sha256 != memory.head_sha256
            or e.memory_sha256 != memory.report_sha256
            or memory.policy_sha256 != e.account_policy_sha256
            or index >= len(p.campaign_sha256s)
            or p.campaign_sha256s[index] != stable_hash(campaign)
            or e.campaign_sha256 != stable_hash(campaign)
            or (p.account, p.venue) != (campaign.account, campaign.venue)
            or not memory.head_signed_ms <= enrolled.seal.signed_ms < campaign.starts_ms
            or e.max_intraday_drawdown_cents > p.drawdown_limit_cents):
        raise ValueError("protected gate enrollment / retained archive scope")


@dataclass(frozen=True, slots=True)
class Review:
    account_guard: Guard
    marks: MarkReport
    blockers: tuple[str, ...]
    ticket: Ticket | None
    report_sha256: str
    authority: str = "PROTECTED_PAPER_GATE_REVIEW_ONLY"
    authorizes_orders: bool = False


def evaluate(enrolled: Enrolled, campaign: Campaign, p: Policy, archive_pin: str,
             memory: Memory, audit: Audit, recovery: Report, marks: MarkReport,
             event: Event) -> Review:
    scope(enrolled, campaign, p, archive_pin, memory)
    g = guard(p, memory, campaign, recovery)
    mark_fields = (marks.campaign_sha256, marks.audit_sha256, marks.enrollment_sha256,
                   marks.memory_sha256, marks.evidence_sha256, marks.evaluated_ms,
                   marks.expires_ms, marks.samples, marks.max_sampled_drawdown_cents,
                   marks.remaining_drawdown_cents, marks.blockers)
    i = next((i for i in campaign.intents if i.identity == event.intent), None)
    if (i is None or event.kind != "RESERVE" or event.leg != "ENTRY"
            or event.campaign_sha256 != stable_hash(campaign)
            or event.sequence != audit.sequence+1 or event.parent_sha256 != audit.head_sha256
            or event.quantity != i.quantity or stable_hash(i) != recovery.intent_sha256
            or recovery.audit_sha256 != audit.report_sha256
            or audit.campaign_sha256 != stable_hash(campaign)
            or marks.audit_sha256 != audit.report_sha256
            or marks.enrollment_sha256 != stable_hash(enrolled)
            or marks.memory_sha256 != memory.report_sha256
            or marks.campaign_sha256 != audit.campaign_sha256
            or marks.evaluated_ms != recovery.evaluated_ms
            or marks.report_sha256 != stable_hash(("apex-online-drawdown-v1", mark_fields))
            or marks.authority != "SAMPLED_INTRADAY_PAPER_VETO_ONLY"
            or marks.authorizes_orders or marks.establishes_continuous_loss_bound):
        raise ValueError("gate event and evidence scope")
    micro = event.quantity*(1 if i.root.startswith("M") else 10)
    if micro != recovery.proposed_micro:
        raise ValueError("gate risk units")
    blockers = set(g.blockers) | set(marks.blockers)
    if not audit.checkpoint_verified or audit.frozen:
        blockers.add("GATE_JOURNAL_UNCERTAIN")
    expiry = min(recovery.expires_ms, marks.expires_ms, i.expires_ms, campaign.expires_ms)
    if not recovery.evaluated_ms <= event.observed_ms < expiry:
        blockers.add("GATE_WINDOW_EXPIRED")
    stress = min(g.remaining_stress_cents, marks.remaining_drawdown_cents)
    if not 0 < recovery.proposed_worst_stress_cents <= stress:
        blockers.add("GATE_STRESS_EXCEEDS_REMAINING_DRAWDOWN")
    if not 0 < micro <= g.micro_ceiling:
        blockers.add("GATE_MICRO_CEILING")
    if recovery.disposition != "POST_LOSS_PAPER_REVIEW_READY":
        blockers.add("GATE_RECOVERY_NOT_READY")
    if not blockers:
        ticket = Ticket(stable_hash(enrolled), memory.report_sha256, memory.head_sha256,
                        audit.report_sha256, stable_hash(event), recovery.report_sha256,
                        g.report_sha256, marks.report_sha256, recovery.evaluated_ms, expiry,
                        g.micro_ceiling, micro, stress, recovery.proposed_worst_stress_cents)
    else:
        ticket = None
    fields = (g, marks, tuple(sorted(blockers)), ticket)
    return Review(*fields, stable_hash(("apex-protected-gate-review-v1", fields)))
