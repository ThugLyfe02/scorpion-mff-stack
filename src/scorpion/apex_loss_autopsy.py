"""Retrospective loss-review queue from complete Wave XXV outcome evidence."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_futures import integer
from .apex_outcome_accountability import Report
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Loss:
    intent: str
    root: str
    paper_net_cents: int
    modeled_net_cents: int | None
    paper_minus_model_cents: int | None
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Work:
    task: str
    affected_intents: tuple[str, ...]
    observed_gross_loss_cents: int


@dataclass(frozen=True, slots=True)
class Autopsy:
    campaign_sha256: str
    outcome_sha256: str
    gap_review_threshold_cents: int
    loss_rows: tuple[Loss, ...]
    unresolved_intents: tuple[str, ...]
    queue: tuple[Work, ...]
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "RETROSPECTIVE_LOSS_DIAGNOSTICS_ONLY"
    establishes_causal_attribution: bool = False
    authorizes_orders: bool = False


def autopsy(c: Campaign, report: Report, gap_review_threshold_cents: int) -> Autopsy:
    integer(gap_review_threshold_cents, 1, 10**9)
    values = (report.protocol_sha256, report.policy_sha256, report.accountability_sha256,
              report.comparison_sha256, report.admission_sha256, report.rows, report.cohorts,
              report.comparison_blockers, report.findings)
    im = {i.identity: i for i in c.intents}
    if (report.report_sha256 != stable_hash(("apex-outcome-accountability-v1", values))
            or report.authority != "DECLARED_PAPER_OUTCOME_DIAGNOSTICS_ONLY"
            or report.authorizes_orders or report.establishes_live_roi
            or len(report.rows) != len(im) or {r.intent for r in report.rows} != set(im)
            or any(r.root != im[r.intent].root or r.planned_quantity != im[r.intent].quantity
                   for r in report.rows)):
        raise ValueError("outcome roster or integrity")
    blockers = set(report.comparison_blockers)
    unknown = tuple(sorted(r.intent for r in report.rows if r.declared_paper_net_cents is None))
    if unknown:
        blockers.add("UNRESOLVED_OUTCOMES")
    losses = []
    tasks: dict[str, list[Loss]] = {}
    for r in report.rows:
        net = r.declared_paper_net_cents
        if net is None or net >= 0:
            continue
        model = r.modeled.net_cents
        gap = r.paper_minus_model_cents
        if gap != (net-model if model is not None else None):
            raise ValueError("loss gap mismatch")
        findings = []
        if r.state != "FULL_ROUND_TRIP":
            findings.append("REVIEW_QUANTITY_OR_LIFECYCLE")
        if (r.decision != "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW"
                or r.reservation_timing_state != "WITHIN_RECORDED_REVIEW_WINDOW"):
            findings.append("REVIEW_DECISION_OR_RESERVATION_CHRONOLOGY")
        if model is None:
            findings.append("REPAIR_MODELED_PATH")
        elif model <= 0:
            findings.append("REVIEW_MODELED_DOWNSIDE_AND_FORECAST")
        if gap is not None and gap <= -gap_review_threshold_cents:
            findings.append("REVIEW_PAPER_MODEL_SHORTFALL")
        if not findings:
            findings.append("REVIEW_RESIDUAL_LOSS_WITHOUT_CAUSAL_CLAIM")
        row = Loss(r.intent, r.root, net, model, gap, tuple(sorted(findings)))
        losses.append(row)
        for name in row.findings:
            tasks.setdefault(name, []).append(row)
    work = [Work(name, tuple(sorted(r.intent for r in affected)),
                 -sum(r.paper_net_cents for r in affected)) for name, affected in tasks.items()]
    work.sort(key=lambda x: (-x.observed_gross_loss_cents, x.task))
    fields = (stable_hash(c), report.report_sha256, gap_review_threshold_cents,
              tuple(losses), unknown, tuple(work), tuple(sorted(blockers)))
    return Autopsy(*fields, stable_hash(("apex-post-loss-autopsy-v1", fields)))
