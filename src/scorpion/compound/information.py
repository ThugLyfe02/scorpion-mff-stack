"""Regime-stratified source lead/lag and explicit availability quality metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from statistics import median

from .ledger import Lake


@dataclass(frozen=True, slots=True)
class LeadLag:
    first: str
    second: str
    regime: str
    matched_events: int
    median_first_lead_ms: float
    first_leads_fraction: float


def matched_lead_lag(
    lake: Lake, *, minimum_matches: int = 10, through: int | None = None
) -> tuple[LeadLag, ...]:
    """Only explicitly linked common market events, never infer linkage from proximity."""
    if minimum_matches < 2:
        raise ValueError("minimum matched events must be at least two")
    groups: dict[tuple[str, str], dict[str, datetime]] = {}
    for rec in lake.records(kind="SIGNAL", through=through):
        b = rec.body
        if b["provenance"] != "OBSERVED":
            continue
        payload = b["payload"]
        common = payload.get("common_event_id")
        regime = payload.get("regime")
        if not isinstance(common, str) or not common or not isinstance(regime, str) or not regime:
            continue
        by_source = groups.setdefault((regime, common), {})
        source = str(b["source"])
        stamp = datetime.fromisoformat(b["available"])
        if source not in by_source or stamp < by_source[source]:
            by_source[source] = stamp
    pairs: dict[tuple[str, str, str], list[float]] = {}
    for (regime, _), group in groups.items():
        for first, second in combinations(sorted(group), 2):
            pairs.setdefault((first, second, regime), []).append(
                (group[second] - group[first]).total_seconds() * 1000
            )
    return tuple(
        LeadLag(a, b, regime, len(vals), median(vals), sum(v > 0 for v in vals) / len(vals))
        for (a, b, regime), vals in sorted(pairs.items())
        if len(vals) >= minimum_matches
    )
