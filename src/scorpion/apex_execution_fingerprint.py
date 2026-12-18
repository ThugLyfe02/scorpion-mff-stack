"""Root/leg/receipt-latency diagnostics of independently reviewed paper fills.

Receipt delay is not order transmission latency. Grouped price gaps are
descriptive, not estimates of causal market impact or future execution costs.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_execution_markout import MarkoutReport
from .apex_futures import integer
from .apex_paper_evidence import PaperFill
from .apex_paper_lifecycle import Campaign
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    latency_boundaries_ms: tuple[int, ...]
    clip_cents_per_contract: int
    quantile_bps: int
    minimum_fills: int

    def __post_init__(self) -> None:
        if (not 1 <= len(self.latency_boundaries_ms) <= 8
                or self.latency_boundaries_ms != tuple(sorted(set(self.latency_boundaries_ms)))):
            raise ValueError("latency bins")
        for b in self.latency_boundaries_ms:
            integer(b, 1, 600_000)
        integer(self.clip_cents_per_contract, 1, 100_000_000)
        integer(self.quantile_bps, 5000, 10000)
        integer(self.minimum_fills, 2, 10000)


@dataclass(frozen=True, slots=True)
class Group:
    root: str
    leg: str
    latency_bin: int
    fills: int
    matched: int
    contracts: int
    adverse_quantile_lower_cents: int
    adverse_quantile_upper_cents: int
    clipped: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Fingerprint:
    campaign_sha256: str
    markout_sha256: str
    policy_sha256: str
    groups: tuple[Group, ...]
    report_sha256: str
    authority: str = "PAPER_EXECUTION_FINGERPRINT_ONLY"
    establishes_causal_latency_effect: bool = False
    establishes_live_execution_cost: bool = False
    authorizes_orders: bool = False


def _quantile(values: list[int], bps: int) -> int:
    return sorted(values)[(len(values)*bps+9999)//10000-1]


def evaluate(campaign: Campaign, fills: tuple[PaperFill, ...], markout: MarkoutReport,
             policy: Policy, seal: Claim, custodian: TrustKey, proof: Claim,
             researcher: TrustKey) -> Fingerprint:
    distinct_keys(custodian, researcher)
    pin = stable_hash(campaign)
    family = stable_hash((pin, policy))
    verify(seal, custodian, "apex-fingerprint-seal", "CUSTODIAN", family)
    verify(proof, researcher, "apex-fingerprint-review", "RESEARCHER",
           stable_hash((family, stable_hash(fills), markout.report_sha256)))
    raw = (markout.evidence_sha256, markout.rows, markout.complete_fills,
           markout.total_adverse_execution_cents, markout.horizon_totals_cents, markout.status)
    if (markout.report_sha256 != stable_hash(("apex-execution-markout-v1", raw))
            or not seal.signed_ms < campaign.starts_ms <= campaign.expires_ms <= proof.signed_ms
            or not 1 <= len(fills) <= 10000):
        raise ValueError("fingerprint scope")
    rows = {r.fill_id: r for r in markout.rows}
    intents = {i.identity: i for i in campaign.intents}
    if (len(rows) != len(markout.rows) or len(fills) != len({f.fill_id for f in fills})
            or set(rows) != {f.fill_id for f in fills}):
        raise ValueError("complete fill roster")
    groups: dict[tuple[str, str, int], list[tuple[int, int | None, bool]]] = {}
    cap = policy.clip_cents_per_contract
    for f in fills:
        i = intents.get(f.intent)
        row = rows[f.fill_id]
        if (i is None or row.intent != f.intent or row.quantity != f.quantity
                or row.fee_cents != f.fee_cents or f.received_ms > proof.signed_ms):
            raise ValueError("fill attribution mismatch")
        adverse = None
        clipped = False
        if row.adverse_execution_cents is not None:
            loss = (max(0, row.adverse_execution_cents)+f.quantity-1)//f.quantity
            adverse, clipped = min(loss, cap), loss > cap
        bin_id = bisect_right(policy.latency_boundaries_ms, f.received_ms-f.executed_ms)
        groups.setdefault((i.root, f.leg, bin_id), []).append((f.quantity, adverse, clipped))
    results = []
    for (root, leg, bin_id), values in sorted(groups.items()):
        matched = sum(v is not None for _, v, _ in values)
        lower = [v if v is not None else 0 for _, v, _ in values]
        upper = [v if v is not None else cap for _, v, _ in values]
        blockers = []
        if matched != len(values):
            blockers.append("UNKNOWN_ARRIVAL_BENCHMARK")
        if matched < policy.minimum_fills:
            blockers.append("INSUFFICIENT_MATCHES")
        if any(clipped for _, _, clipped in values):
            blockers.append("CLIPPED_OUTLIER")
        results.append(Group(root, leg, bin_id, len(values), matched, sum(q for q, _, _ in values),
                             _quantile(lower, policy.quantile_bps),
                             _quantile(upper, policy.quantile_bps),
                             sum(c for _, _, c in values), tuple(sorted(blockers))))
    values_out = (pin, markout.report_sha256, stable_hash(policy), tuple(results))
    return Fingerprint(*values_out, stable_hash(("apex-execution-fingerprint-v1", values_out)))
