"""Model-blind directional scoring packet and independently executable scorer.

No implementation, model coefficients, expected score, signal IDs, instruments,
or trading action is exported. Outcome labels remain vendor observations. This
replicates arithmetic, not alpha discovery or independent market acquisition.
"""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean
from typing import Any

from .ledger import IntegrityError, digest

SCHEMA = "scorpion.blind-direction-packet.v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False}
METRIC_FIELDS = frozenset(
    {
        "opportunities",
        "sessions",
        "forecast_count",
        "matched_direction",
        "matched_direction_sessions",
        "actual_up",
        "actual_not_up",
        "brier",
        "raw_brier",
        "raw_lower",
        "raw_upper",
        "neutral_lower",
        "neutral_upper",
    }
)


def packet(rows: list[tuple[str, float | None, float | None, bool | None]]) -> dict[str, Any]:
    """Pseudonymize sessions to ordinal positions; retain every missing opportunity."""
    days = {d: i for i, d in enumerate(sorted({r[0] for r in rows}))}
    body = {
        "schema": SCHEMA,
        "rows": [[days[d], baseline, forecast, actual] for d, baseline, forecast, actual in rows],
        **AUTHORITY,
    }
    return {**body, "packet_hash": digest(body)}


def evaluate(value: dict[str, Any]) -> dict[str, Any]:
    """Independent implementation using binary loss differences; no model imports."""
    if set(value) != {"schema", "rows", "packet_hash", *AUTHORITY} or (
        value["schema"] != SCHEMA
        or any(value[k] is not v for k, v in AUTHORITY.items())
        or digest({k: v for k, v in value.items() if k != "packet_hash"}) != value["packet_hash"]
        or not isinstance(value["rows"], list)
    ):
        raise IntegrityError("invalid blind packet")
    days: dict[int, list[tuple[float, float, float, float]]] = defaultdict(list)
    losses, raw_losses = [], []
    known_days = set()
    count = up = forecast_count = 0
    for row in value["rows"]:
        if not isinstance(row, list) or len(row) != 4:
            raise IntegrityError("invalid blind row")
        d, b, p, y = row
        if type(d) is not int or d < 0 or (y is not None and type(y) is not bool):
            raise IntegrityError("invalid blind row label")
        for number in (b, p):
            if number is not None and (
                type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number <= 1
            ):
                raise IntegrityError("invalid blind probability")
        forecast_count += p is not None
        if b is None or p is None:
            bounds = (-1.0, 1.0, -0.75, 0.25)
        else:
            vals = [int(y)] if y is not None else [0, 1]
            # Algebraic expansion independent from the production squared-loss routine.
            raw = [(b - p) * (b + p - 2 * a) for a in vals]
            neutral = [(0.5 - p) * (0.5 + p - 2 * a) for a in vals]
            bounds = (min(raw), max(raw), min(neutral), max(neutral))
            if y is not None:
                count += 1
                up += int(y)
                known_days.add(d)
                losses.append((p - int(y)) ** 2)
                raw_losses.append((b - int(y)) ** 2)
        days[d].append(bounds)
    if set(days) != set(range(len(days))):
        raise IntegrityError("noncontiguous blind session ordinals")
    summaries = [tuple(mean(x[i] for x in values) for i in range(4)) for values in days.values()]
    metrics = {
        "opportunities": len(value["rows"]),
        "sessions": len(days),
        "forecast_count": forecast_count,
        "matched_direction": count,
        "matched_direction_sessions": len(known_days),
        "actual_up": up,
        "actual_not_up": count - up,
        "brier": mean(losses) if losses else None,
        "raw_brier": mean(raw_losses) if raw_losses else None,
        **{
            key: mean(x[i] for x in summaries) if summaries else None
            for i, key in enumerate(("raw_lower", "raw_upper", "neutral_lower", "neutral_upper"))
        },
    }
    return {"packet_hash": value["packet_hash"], "metrics": metrics, **AUTHORITY}


def discrepancies(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    if set(actual) != METRIC_FIELDS:
        raise IntegrityError("blind metrics missing or unexpected fields")
    differences = []
    for key, x in actual.items():
        y = expected.get(key)
        if x is None or y is None:
            same = key in expected and x is y
        elif type(x) is int:
            same = type(y) is int and x == y
        else:
            same = (
                type(x) is float
                and type(y) in (int, float)
                and math.isclose(x, y, abs_tol=1e-12, rel_tol=1e-12)
            )
        if not same:
            differences.append(key)
    return sorted(differences)
