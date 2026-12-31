"""Small deterministic probability calibration and selective shadow utility.

No dependency on a network/model endpoint. All features are bounded, declared
and derived from a committed campaign case and its opening quote. Direction
means strictly higher midpoint at the registered horizon, not profitable trade.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean
from typing import Any

from .ledger import IntegrityError

CAP = 50.0
FOLLOW_THRESHOLD = 0.65
MODELS = ("PRIOR_ONLY", "MOMENTUM_CALIBRATION", "CONTEXT_CALIBRATION")
FEATURES = (
    "bias",
    "momentum_logit_over_4",
    "side",
    "spread_over_100bps",
    "momentum_x_side",
    "quote_count_log",
)
WIDTHS = {name: width for name, width in zip(MODELS, (1, 2, 6), strict=True)}
FIT_STEPS = 200
L2 = 0.05
RATE = 0.35


@dataclass(frozen=True, slots=True)
class Row:
    signal_id: str
    case_id: str | None
    day: str
    raw_probability: float | None
    features: tuple[float, ...] | None
    actual: bool | None
    side: int | None
    execution_value: float | None
    deadline: str | None


def features(case: dict[str, Any], opening: dict[str, Any], side: int | None) -> tuple[float, ...]:
    p = case["challenger_probability"]
    bid, ask = opening["bid"], opening["ask"]
    if (
        type(p) not in (int, float)
        or not 0 < p < 1
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in (bid, ask))
        or not 0 < bid <= ask
        or not isinstance(case["quote_ids"], list)
        or len(case["quote_ids"]) < 2
    ):
        raise IntegrityError("invalid committed feature inputs")
    m = max(-1.0, min(1.0, math.log(p / (1 - p)) / 4))
    s = float(side if side in (-1, 1) else 0)
    spread = min(1.0, (ask - bid) / ((ask + bid) / 2) * 100)
    count = min(1.0, math.log1p(len(case["quote_ids"])) / math.log1p(100))
    return (1.0, m, s, spread, m * s, count)


def predict(model: dict[str, Any], vector: tuple[float, ...]) -> float:
    name, weights = model["name"], model["weights"]
    if (
        name not in WIDTHS
        or len(weights) != WIDTHS[name]
        or len(vector) != len(FEATURES)
        or any(type(x) not in (float, int) or not math.isfinite(x) or abs(x) > 16 for x in weights)
        or any(not math.isfinite(x) or abs(x) > 1 for x in vector)
        or vector[0] != 1.0
    ):
        raise IntegrityError("invalid frozen probability model")
    z = max(-12.0, min(12.0, sum(w * x for w, x in zip(weights, vector, strict=False))))
    return 1 / (1 + math.exp(-z))


def fit(rows: list[Row], name: str) -> dict[str, Any]:
    """Deterministic session-balanced ridge logistic fit; fixed finite model family."""
    buckets: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if row.features is not None and row.actual is not None:
            buckets[row.day].append(row)
    if not buckets or name not in WIDTHS:
        raise ValueError("insufficient training rows or unknown model")
    weighted = [(row, 1 / (len(buckets) * len(items))) for items in buckets.values() for row in items]
    weights = [0.0] * WIDTHS[name]
    for _ in range(FIT_STEPS):
        gradient = [0.0] * len(weights)
        model = {"name": name, "weights": weights}
        for row, mass in weighted:
            if row.features is None:
                raise IntegrityError("training feature missing")
            error = predict(model, row.features) - float(row.actual is True)
            for index in range(len(weights)):
                gradient[index] += mass * error * row.features[index]
        weights = [
            max(-16.0, min(16.0, weight - RATE * (g + L2 * weight)))
            for weight, g in zip(weights, gradient, strict=True)
        ]
    return {"name": name, "weights": weights}


def follow(p: float, side: int | None) -> bool:
    """Only consider the original hypothetical signal side; never reverse an order."""
    return bool((side == 1 and p >= FOLLOW_THRESHOLD) or (side == -1 and p <= 1 - FOLLOW_THRESHOLD))


def _interval(probability: float, base: float) -> tuple[float, float]:
    possible = [(base - y) ** 2 - (probability - y) ** 2 for y in (0, 1)]
    return min(possible), max(possible)


def evaluate(rows: list[Row], predictions: dict[str, float]) -> dict[str, Any]:
    """Matched proper scoring plus separately bounded execution-policy economics.

    Missing prediction or outcome remains in the full denominator. For a
    committed prediction with a missing label, use its exact two-label loss
    interval; absent predictions use the full loss-difference interval.
    """
    daily: dict[str, list[tuple[float, float, float, float, float, float, float, float]]] = (
        defaultdict(list)
    )
    paired = issued = correct = issued_scored = execution_known = 0
    bins: dict[int, list[tuple[float, bool]]] = defaultdict(list)
    direction_days: set[str] = set()
    execution_days: set[str] = set()
    briers: list[float] = []
    raw_briers: list[float] = []
    ups = downs = 0
    execution_values: list[float] = []
    for r in rows:
        p = predictions.get(r.signal_id)
        if p is not None and (not math.isfinite(p) or not 0 <= p <= 1):
            raise IntegrityError("bad probability receipt")
        if p is None or r.raw_probability is None:
            raw_lo, raw_hi, neutral_lo, neutral_hi = -1.0, 1.0, -0.75, 0.25
        else:
            raw_lo, raw_hi = _interval(p, r.raw_probability)
            neutral_lo, neutral_hi = _interval(p, 0.5)
            if r.actual is not None:
                y = float(r.actual)
                brier = (p - y) ** 2
                prior = (r.raw_probability - y) ** 2
                raw_lo = raw_hi = prior - brier
                neutral_lo = neutral_hi = 0.25 - brier
                paired += 1
                direction_days.add(r.day)
                briers.append(brier)
                raw_briers.append(prior)
                bins[min(9, int(p * 10))].append((p, r.actual))
                ups += r.actual
                downs += not r.actual
        # Source benchmark always follows its original hypothetical side at the
        # exact same fixed execution cell. The challenger either follows or abstains.
        if p is None or r.side is None:
            econ_lo, econ_hi, value_lo, value_hi = -CAP, CAP, -CAP, CAP
        else:
            take = follow(p, r.side)
            issued += take
            if take and r.actual is not None:
                issued_scored += 1
                correct += (r.side == 1) == r.actual
            if r.execution_value is None:
                econ_lo, econ_hi = (0.0, 0.0) if take else (-CAP, CAP)
                value_lo, value_hi = (-CAP, CAP) if take else (0.0, 0.0)
            else:
                execution_known += 1
                execution_days.add(r.day)
                v = max(-CAP, min(CAP, r.execution_value))
                econ_lo = econ_hi = 0.0 if take else -v
                value_lo = value_hi = v if take else 0.0
                execution_values.append(value_lo)
        daily[r.day].append(
            (raw_lo, raw_hi, neutral_lo, neutral_hi, econ_lo, econ_hi, value_lo, value_hi)
        )
    sessions: list[dict[str, Any]] = [
        {
            "session": day,
            "opportunities": len(values),
            "raw_lower": mean(x[0] for x in values),
            "raw_upper": mean(x[1] for x in values),
            "neutral_lower": mean(x[2] for x in values),
            "neutral_upper": mean(x[3] for x in values),
            "execution_lower_bps": mean(x[4] for x in values),
            "execution_upper_bps": mean(x[5] for x in values),
            "policy_value_lower_bps": mean(x[6] for x in values),
            "policy_value_upper_bps": mean(x[7] for x in values),
        }
        for day, values in sorted(daily.items())
    ]

    def aggregate(key: str) -> float | None:
        return mean(s[key] for s in sessions) if sessions else None

    def loso(key: str) -> float | None:
        values = [s[key] for s in sessions]
        return (sum(values) - max(values)) / (len(values) - 1) if len(values) > 1 else None

    total = len(rows)
    reliability = [
        {
            "bin": b,
            "count": len(v),
            "mean_probability": mean(x[0] for x in v),
            "observed_up_fraction": mean(x[1] for x in v),
        }
        for b, v in sorted(bins.items())
    ]
    return {
        "opportunities": total,
        "sessions": len(sessions),
        "forecast_count": sum(r.signal_id in predictions for r in rows),
        "matched_direction": paired,
        "matched_direction_sessions": len(direction_days),
        "matched_execution_sessions": len(execution_days),
        "matched_execution": execution_known,
        "direction_coverage": paired / total if total else 0.0,
        "execution_coverage": execution_known / total if total else 0.0,
        "actual_up": ups,
        "actual_not_up": downs,
        "brier": mean(briers) if briers else None,
        "raw_brier": mean(raw_briers) if raw_briers else None,
        "reliability_bins": reliability,
        "expected_calibration_error_descriptive": (
            sum(
                v["count"] * abs(v["mean_probability"] - v["observed_up_fraction"])
                for v in reliability
            )
            / paired
            if paired
            else None
        ),
        "issued": issued,
        "issued_scored": issued_scored,
        "issued_fraction": issued / total if total else 0.0,
        "issued_direction_accuracy": correct / issued_scored if issued_scored else None,
        "mean_observed_policy_value_bps": mean(execution_values) if execution_values else None,
        "raw_lower": aggregate("raw_lower"),
        "raw_upper": aggregate("raw_upper"),
        "neutral_lower": aggregate("neutral_lower"),
        "neutral_upper": aggregate("neutral_upper"),
        "raw_loso_lower": loso("raw_lower"),
        "neutral_loso_lower": loso("neutral_lower"),
        "execution_lower_bps": aggregate("execution_lower_bps"),
        "execution_upper_bps": aggregate("execution_upper_bps"),
        "execution_loso_lower_bps": loso("execution_lower_bps"),
        "policy_value_lower_bps": aggregate("policy_value_lower_bps"),
        "policy_value_upper_bps": aggregate("policy_value_upper_bps"),
        "per_session": sessions,
        "uncertainty": "SESSION_EQUAL_WEIGHT_IDENTIFICATION_BOUNDS_NOT_CONFIDENCE_INTERVAL",
        "actual_fill_claim": False,
        "execution_authority": False,
        "promotion_authority": False,
    }
