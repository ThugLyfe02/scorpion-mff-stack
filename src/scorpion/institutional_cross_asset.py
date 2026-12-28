"""Prespecified lead/lag diagnostics with purged train/holdout, not causal inference.

Only complete consecutive, equally spaced observations admitted. A missing row
or late observation invalidates its pair instead of forward filling.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .institutional_filings import MAX_NS
from .market_intelligence_assets import integer


@dataclass(frozen=True, slots=True)
class Observation:
    event_ns: int
    known_ns: int
    value: int

    def __post_init__(self) -> None:
        integer(self.event_ns, 1, MAX_NS)
        integer(self.known_ns, self.event_ns, MAX_NS)
        integer(self.value, -10**12, 10**12)


def _pearson(pairs: list[tuple[int, int]]) -> float | None:
    n = len(pairs)
    if n < 20:
        return None
    sx, sy = sum(x for x, _ in pairs), sum(y for _, y in pairs)
    xx = n*sum(x*x for x, _ in pairs)-sx*sx
    yy = n*sum(y*y for _, y in pairs)-sy*sy
    xy = n*sum(x*y for x, y in pairs)-sx*sy
    if xx <= 0 or yy <= 0:
        return None
    return max(-1.0, min(1.0, xy/math.sqrt(xx*yy)))


def lag_diagnostic(lead: tuple[Observation, ...], lagged: tuple[Observation, ...], *,
                   as_of_ns: int, split_ns: int, interval_ns: int, lag_steps: int,
                   embargo_ns: int) -> dict[str, Any]:
    integer(as_of_ns, 1, MAX_NS)
    integer(split_ns, 1, as_of_ns)
    integer(interval_ns, 1, 86_400*10**9)
    integer(lag_steps, 1, 100)
    integer(embargo_ns, interval_ns*lag_steps, 7*86400*10**9)
    if len(lead)+len(lagged) > 100_000:
        raise ValueError("cross asset observation bound")
    x = {o.event_ns: o for o in lead if o.known_ns <= as_of_ns}
    y = {o.event_ns: o for o in lagged if o.known_ns <= as_of_ns}
    if len(x) != sum(o.known_ns <= as_of_ns for o in lead) or len(y) != sum(
        o.known_ns <= as_of_ns for o in lagged
    ):
        raise ValueError("duplicate observation")
    timing = interval_ns*lag_steps
    fit, hold = [], []
    rejected = purged = 0
    base = min(x, default=0)
    for t, left in sorted(x.items()):
        if (t-base) % interval_ns:
            raise ValueError("irregular time grid")
        target = t+timing
        right = y.get(target)
        # Feature must actually be known before the outcome's event time.
        if right is None or left.known_ns >= target:
            rejected += 1
        elif right.known_ns <= split_ns and t < split_ns:
            fit.append((left.value, right.value))
        elif t > split_ns+embargo_ns:
            hold.append((left.value, right.value))
        else:
            purged += 1
    return {"fit_pairs": len(fit), "holdout_pairs": len(hold), "missing_or_late": rejected,
            "purged": purged, "lag_steps": lag_steps, "fit_correlation": _pearson(fit),
            "holdout_correlation": _pearson(hold), "causal_link_verified": False,
            "authorizes_orders": False}
