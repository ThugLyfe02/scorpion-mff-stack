"""Matched modeled-versus-reconciled paper execution gap; no causal attribution."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_paper_bridge import IntegratedPaper
from .apex_paper_lifecycle import Campaign
from .apex_runner_native import RunnerReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class GapCell:
    intent: str
    signal: str
    modeled_net_cents: int | None
    paper_net_cents: int | None
    paper_minus_model_cents: int | None
    state: str


@dataclass(frozen=True, slots=True)
class GapReport:
    evidence_sha256: str
    cells: tuple[GapCell, ...]
    matched: int
    total_gap_cents: int | None
    status: str
    report_sha256: str
    authority: str = "MATCHED_PAPER_DIAGNOSTICS_ONLY"
    establishes_live_roi: bool = False
    establishes_causal_execution_cost: bool = False
    authorizes_orders: bool = False


def compare(campaign: Campaign, paper: IntegratedPaper, plan: Plan,
            modeled: RunnerReport, arm: str,
            delay: int, stress_ticks: int, model_claim: Claim, researcher: TrustKey,
            paper_claim: Claim, observer: TrustKey) -> GapReport:
    distinct_keys(researcher, observer)
    identifier(arm)
    integer(delay, 0, 120000)
    integer(stress_ticks, 0, 100)
    p = (paper.campaign_sha256, paper.audit_sha256, paper.paper, paper.marks, paper.status,
         paper.blockers)
    r = (modeled.plan_sha256, modeled.admission_sha256, modeled.policy_sha256, modeled.paths)
    if (paper.report_sha256 != stable_hash(("apex-paper-integrated-v1", p))
            or paper.campaign_sha256 != stable_hash(campaign)
            or modeled.plan_sha256 != stable_hash(plan)
            or modeled.report_sha256 != stable_hash(("apex-native-runners-v1", r))):
        raise ValueError("execution gap report binding")
    scope = stable_hash((campaign, modeled.report_sha256, arm, delay, stress_ticks))
    verify(model_claim, researcher, "apex-execution-gap-model", "RESEARCHER", scope)
    verify(paper_claim, observer, "apex-execution-gap-paper", "PAPER_OBSERVER",
           stable_hash((scope, paper.report_sha256)))
    if model_claim.signed_ms >= paper_claim.signed_ms:
        raise ValueError("model and paper review chronology")
    selected = [row for row in modeled.paths if (row.policy, row.delay_ms, row.stress_ticks)
                == (arm, delay, stress_ticks)]
    paths = {row.signal: row for row in selected}
    actual = {row.intent: row for row in paper.paper.rows}
    if (len(paths) != len(selected) or len(actual) != len(paper.paper.rows)
            or len({i.signal for i in campaign.intents}) != len(campaign.intents)
            or set(paths) != {i.signal for i in campaign.intents}
            or set(actual) != {i.identity for i in campaign.intents}):
        raise ValueError("complete one-to-one intent and signal roster required")
    signals = {s.identity: s for s in plan.signals}
    if any(i.signal not in signals or signals[i.signal].side != i.side
           or signals[i.signal].kind != "DIRECTIONAL"
           or signals[i.signal].received_ms > i.created_ms for i in campaign.intents):
        raise ValueError("direction or signal receipt mismatch")
    cells: list[GapCell] = []
    for i in campaign.intents:
        a, b = actual[i.identity], paths[i.signal]
        model_net = (b.net_cents if b.state == "MODELED" and b.symbol == i.symbol and b.marks
                     and b.marks[0].executed_quantity == i.quantity else None)
        paper_net = (a.net_cents if a.status == "ROUND_TRIP_RECONCILED"
                     and a.entered == a.exited == i.quantity
                     and paper.status == "PAPER_EVIDENCE_READY_FOR_INDEPENDENT_REVIEW"
                     and not paper.blockers else None)
        gap = paper_net-model_net if paper_net is not None and model_net is not None else None
        cells.append(GapCell(i.identity, i.signal, model_net, paper_net, gap,
                             "MATCHED" if gap is not None else "UNKNOWN"))
    matched = sum(c.paper_minus_model_cents is not None for c in cells)
    total = (sum(c.paper_minus_model_cents or 0 for c in cells)
             if matched == len(cells) else None)
    values = (stable_hash((scope, model_claim, paper_claim)), tuple(cells), matched, total,
              "COMPLETE" if total is not None else "UNKNOWN_CELLS")
    return GapReport(*values, stable_hash(("apex-execution-gap-v1", values)))
