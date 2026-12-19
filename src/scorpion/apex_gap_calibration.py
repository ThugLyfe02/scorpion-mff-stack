"""Predeclared multi-campaign model-to-paper discrepancy diagnostics.

Gaps include strategy, simulation and venue effects; they are not causal
execution-cost estimates. Quantiles are descriptive, not predictive guarantees.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_execution_gap import GapReport
from .apex_futures import TICK_CENTS, integer
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    clip_cents_per_contract: int
    quantile_bps: int
    minimum_campaigns: int
    minimum_matched: int

    def __post_init__(self) -> None:
        integer(self.clip_cents_per_contract, 1, 100_000_000)
        integer(self.quantile_bps, 5000, 10000)
        integer(self.minimum_campaigns, 2, 128)
        integer(self.minimum_matched, 2, 65536)


@dataclass(frozen=True, slots=True)
class Evidence:
    campaign: Campaign
    gap: GapReport
    claim: Claim


@dataclass(frozen=True, slots=True)
class RootReview:
    root: str
    eligible: int
    matched: int
    observed_campaigns: int
    clipped_count: int
    adverse_quantile_lower_cents: int
    adverse_quantile_upper_cents: int
    max_leave_campaign_upper_cents: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Calibration:
    family_sha256: str
    evidence_sha256: str
    roots: tuple[RootReview, ...]
    report_sha256: str
    authority: str = "DESCRIPTIVE_MODEL_PAPER_GAP_ONLY"
    establishes_live_cost: bool = False
    predicts_future_quantiles: bool = False
    authorizes_parameter_changes: bool = False
    authorizes_orders: bool = False


def _quantile(values: list[int], bps: int) -> int:
    return sorted(values)[(len(values)*bps+9999)//10000-1]


def evaluate(campaigns: tuple[Campaign, ...], policy: Policy, entries: tuple[Evidence, ...],
             seal: Claim, custodian: TrustKey, observer: TrustKey) -> Calibration:
    distinct_keys(custodian, observer)
    pins = tuple(stable_hash(c) for c in campaigns)
    family = stable_hash((pins, policy))
    verify(seal, custodian, "apex-gap-calibration-seal", "CUSTODIAN", family)
    if (not 2 <= len(campaigns) <= 128 or len(set(pins)) != len(pins)
            or len({c.identity for c in campaigns}) != len(campaigns)
            or tuple(stable_hash(e.campaign) for e in entries) != pins
            or any(a.expires_ms > b.starts_ms for a, b in zip(campaigns, campaigns[1:],
                                                            strict=False))
            or seal.signed_ms >= campaigns[0].starts_ms):
        raise ValueError("complete sealed campaign family required")
    all_signals = [i.signal for c in campaigns for i in c.intents]
    if len(all_signals) != len(set(all_signals)):
        raise ValueError("signal reused across campaigns")
    groups: dict[str, list[tuple[str, int | None, bool]]] = {}
    cap = policy.clip_cents_per_contract
    for e in entries:
        c, gap = e.campaign, e.gap
        raw = (gap.evidence_sha256, gap.cells, gap.matched, gap.total_gap_cents, gap.status)
        if gap.report_sha256 != stable_hash(("apex-execution-gap-v1", raw)):
            raise ValueError("gap digest")
        verify(e.claim, observer, "apex-gap-calibration-observation", "PAPER_OBSERVER",
               stable_hash((family, stable_hash(c), gap.report_sha256)))
        if e.claim.signed_ms < c.expires_ms:
            raise ValueError("campaign not closed before review")
        by_intent = {g.intent: g for g in gap.cells}
        if set(by_intent) != {i.identity for i in c.intents} or len(by_intent) != len(gap.cells):
            raise ValueError("full gap intent roster required")
        matched = sum(g.state == "MATCHED" for g in gap.cells)
        total = (sum(g.paper_minus_model_cents or 0 for g in gap.cells)
                 if matched == len(gap.cells) else None)
        if (gap.matched != matched or gap.total_gap_cents != total
                or gap.status != ("COMPLETE" if total is not None else "UNKNOWN_CELLS")):
            raise ValueError("gap summary mismatch")
        for i in c.intents:
            row = by_intent[i.identity]
            if row.signal != i.signal:
                raise ValueError("gap signal mismatch")
            adverse = None
            clipped = False
            if row.state == "MATCHED":
                if (row.modeled_net_cents is None or row.paper_net_cents is None
                        or row.paper_minus_model_cents != row.paper_net_cents-row.modeled_net_cents):
                    raise ValueError("gap arithmetic")
                # Round adverse discrepancy upward per entry contract. Gains
                # cannot offset adverse gaps; clipping bounds sensitivity.
                loss = (max(0, row.modeled_net_cents-row.paper_net_cents)+i.quantity-1)//i.quantity
                adverse, clipped = min(loss, cap), loss > cap
            elif row.state != "UNKNOWN" or row.paper_minus_model_cents is not None:
                raise ValueError("unknown gap state")
            groups.setdefault(i.root, []).append((c.identity, adverse, clipped))
    output = []
    for root in sorted(TICK_CENTS):
        rows = groups.get(root, [])
        if not rows:
            continue
        known = [v for _, v, _ in rows if v is not None]
        observed = {c for c, v, _ in rows if v is not None}
        low = [v if v is not None else 0 for _, v, _ in rows]
        high = [v if v is not None else cap for _, v, _ in rows]
        leave = []
        for campaign in {c for c, _, _ in rows}:
            rest = [v if v is not None else cap for c, v, _ in rows if c != campaign]
            if rest:
                leave.append(_quantile(rest, policy.quantile_bps))
        blockers: set[str] = set()
        if len(known) != len(rows):
            blockers.add("UNKNOWN_GAPS")
        if len(known) < policy.minimum_matched:
            blockers.add("INSUFFICIENT_MATCHES")
        if len(observed) < policy.minimum_campaigns:
            blockers.add("INSUFFICIENT_CAMPAIGNS")
        if any(clipped for _, _, clipped in rows):
            blockers.add("OUTLIER_CLIPPED")
        output.append(RootReview(root, len(rows), len(known), len(observed),
                                 sum(f for _, _, f in rows), _quantile(low, policy.quantile_bps),
                                 _quantile(high, policy.quantile_bps),
                                 max(leave) if leave else None, tuple(sorted(blockers))))
    values = (family, stable_hash(entries), tuple(output))
    return Calibration(*values, stable_hash(("apex-gap-calibration-v1", values)))
