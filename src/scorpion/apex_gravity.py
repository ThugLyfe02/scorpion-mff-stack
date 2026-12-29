"""Receipt-causal cross-index confirmation diagnostics.

Uses only dated NQ/ES books, normalized midpoint changes before the cutoff and
fixed-horizon original outcomes. No causal lead/lag identification, correlation
independence, order-flow inference, or trading recommendation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .apex_echo import _validate
from .apex_evidence_envelope import ExactMean
from .apex_frontier import Book, FrontierReport, _mid2, _snapshot, index_tape
from .apex_futures import ROOTS, Contract, Plan, Quote, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class GravityPolicy:
    lookback_ms: int
    threshold_bps: int
    delay_ms: int
    stress_ticks: int
    clip_cents: int

    def __post_init__(self) -> None:
        integer(self.lookback_ms, 1, 120_000)
        integer(self.threshold_bps, 0, 1000)
        integer(self.delay_ms, 0, 120_000)
        integer(self.stress_ticks, 0, 100)
        integer(self.clip_cents, 1, 100_000_000)


@dataclass(frozen=True, slots=True)
class ReturnRatio:
    change_mid2: int
    base_mid2: int

    def aligned(self, side: int, threshold_bps: int) -> bool:
        # Require strict directional alignment even at zero threshold.
        numerator = side*self.change_mid2
        return numerator > 0 and numerator*10000 >= threshold_bps*self.base_mid2


@dataclass(frozen=True, slots=True)
class GravityRow:
    signal: str
    root: str
    primary_symbol: str | None
    peer_symbol: str | None
    cutoff_ms: int
    primary_return: ReturnRatio | None
    peer_return: ReturnRatio | None
    category: str
    baseline_net2: int | None


@dataclass(frozen=True, slots=True)
class GravityCell:
    root: str
    gate: str
    eligible: int
    matched: int
    admitted: int
    abstained: int
    unknown: int
    contrast_lower: ExactMean | None
    contrast_upper: ExactMean | None


@dataclass(frozen=True, slots=True)
class GravityReport:
    frontier_sha256: str
    policy_sha256: str
    rows: tuple[GravityRow, ...]
    cells: tuple[GravityCell, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    establishes_price_discovery: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def _contract(plan: Plan, root: str, start: int, end: int) -> Contract | None:
    return next((c for c in plan.contracts if c.root == root
                 and c.start_ms <= start and end < c.end_ms), None)


def _return(book: Book, c: Contract, plan: Plan, start: int, end: int) -> ReturnRatio | None:
    a, b = _snapshot(book, start, plan, c, 0), _snapshot(book, end, plan, c, 0)
    if a is None or b is None or a.received_ms >= b.received_ms:
        return None
    # Exact ratio rather than comparing incomparable index-point moves.
    return ReturnRatio(_mid2(b)-_mid2(a), _mid2(a))


def analyze_gravity(plan: Plan, tape: tuple[Quote, ...], frontier: FrontierReport,
                    policy: GravityPolicy) -> GravityReport:
    if (policy.delay_ms not in plan.delays_ms or policy.stress_ticks not in plan.stress_ticks
            or frontier.tape_sha256 != stable_hash(tape)):
        raise ValueError("gravity grid or tape mismatch")
    lookup = _validate(plan, frontier)
    books = index_tape(plan, tape)
    empty = Book((), ())
    rows = []
    for s in plan.signals:
        root = ROOTS[s.underlying][0]
        peer = "ES" if root == "NQ" else "NQ"
        cutoff = s.received_ms+policy.delay_ms
        start = cutoff-policy.lookback_ms
        c, other = _contract(plan, root, start, cutoff), _contract(plan, peer, start, cutoff)
        base = lookup[(s.identity, root, policy.delay_ms, policy.stress_ticks, "IMMEDIATE")]
        primary = secondary = None
        if s.kind != "DIRECTIONAL":
            category = "NON_DIRECTIONAL"
        elif (cutoff >= s.received_ms+plan.horizon_ms or c is None or other is None
              or c.symbol != base.symbol or c.symbol[len(root):] != other.symbol[len(peer):]):
            category = "FEATURE_UNKNOWN"
        else:
            primary = _return(books.get(c.symbol, empty), c, plan, start, cutoff)
            secondary = _return(books.get(other.symbol, empty), other, plan, start, cutoff)
            if primary is None or secondary is None:
                category = "FEATURE_UNKNOWN"
            else:
                a, b = (v.aligned(s.side, policy.threshold_bps) for v in (primary, secondary))
                category = ("BOTH_ALIGNED" if a and b else "PRIMARY_ONLY" if a else
                            "PEER_ONLY" if b else "NEITHER")
        rows.append(GravityRow(s.identity, root, c.symbol if c is not None else None,
                               other.symbol if other is not None else None, cutoff,
                               primary, secondary, category, base.net2))
    grouped: dict[str, list[GravityRow]] = defaultdict(list)
    for row in rows:
        if row.category != "NON_DIRECTIONAL":
            grouped[row.root].append(row)
    cells = []
    cap = 2*policy.clip_cents
    for root, group in sorted(grouped.items()):
        for gate, categories in (
            ("PRIMARY_CONFIRM", {"BOTH_ALIGNED", "PRIMARY_ONLY"}),
            ("PEER_CONFIRM", {"BOTH_ALIGNED", "PEER_ONLY"}),
            ("BOTH_CONFIRM", {"BOTH_ALIGNED"}),
        ):
            known = [r for r in group if r.category != "FEATURE_UNKNOWN"]
            matched = [r for r in known if r.baseline_net2 is not None]
            # Difference vs unconditional immediate baseline: admitted=0;
            # abstained=-baseline P&L. Missing baseline remains unknown.
            delta = sum(max(-cap, min(cap, -r.baseline_net2))
                        for r in matched if r.category not in categories
                        and r.baseline_net2 is not None)
            unknown = len(group)-len(matched)
            cells.append(GravityCell(root, gate, len(group), len(matched),
                                     sum(r.category in categories for r in known),
                                     sum(r.category not in categories for r in known),
                                     unknown, ExactMean(delta-unknown*cap, len(group)),
                                     ExactMean(delta+unknown*cap, len(group))))
    material = (frontier.report_sha256, stable_hash(policy), tuple(rows), tuple(cells))
    return GravityReport(*material, stable_hash(("apex-gravity-v1", material)))
