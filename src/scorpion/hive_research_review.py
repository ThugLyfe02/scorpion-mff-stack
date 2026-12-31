"""Offline research and linear-exposure review; no signals, transport or orders."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from fractions import Fraction


def _integer(value: int, *, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


@dataclass(frozen=True, slots=True)
class Window:
    train_start: int
    train_end: int
    holdout_start: int
    holdout_end: int
    report_at: int
    embargo: int

    def __post_init__(self) -> None:
        if (
            not all(_integer(x, low=0, high=10**19) for x in (
                self.train_start, self.train_end, self.holdout_start,
                self.holdout_end, self.report_at, self.embargo,
            ))
            or not self.train_start < self.train_end < self.holdout_start < self.holdout_end
            or self.report_at < self.holdout_end
            or self.holdout_start - self.train_end < self.embargo
        ):
            raise ValueError("invalid chronological window")


@dataclass(frozen=True, slots=True)
class Pair:
    key: str
    decision_at: int
    features_known_at: int
    outcome_received_at: int | None
    baseline_gross: int | None
    challenger_gross: int | None
    baseline_cost: int
    challenger_cost: int

    def __post_init__(self) -> None:
        if (
            not self.key or not all(_integer(x, low=0, high=10**19) for x in (
                self.decision_at, self.features_known_at, self.baseline_cost, self.challenger_cost,
            ))
            or self.features_known_at > self.decision_at
            or any(value is not None and not _integer(value, low=-10**15, high=10**15)
                   for value in (self.baseline_gross, self.challenger_gross))
        ):
            raise ValueError("invalid paired evidence")
        observed = self.baseline_gross is not None or self.challenger_gross is not None
        if self.outcome_received_at is None:
            if observed:
                raise ValueError("missing outcome receipt timestamp")
        elif (
            not _integer(self.outcome_received_at, low=0, high=10**19)
            or self.outcome_received_at <= self.decision_at
        ):
            raise ValueError("invalid outcome receipt")


@dataclass(frozen=True, slots=True)
class Cohort:
    count: int
    matched: int
    unknown: int
    clipped: int
    lower: str
    upper: str
    complete_mean: str | None


def review_pairs(
    window: Window, roster: tuple[tuple[str, int], ...], pairs: tuple[Pair, ...],
    contrast_cap: int,
) -> Cohort:
    """Fixed holdout of clipped net differences, preserving incomplete observations.

    Bounds are finite-roster descriptive bounds on a *clipped* contrast,
    not confidence intervals or bounds on unclipped returns.
    """
    if not _integer(contrast_cap, low=1, high=10**15) or not 1 <= len(roster) <= 100_000:
        raise ValueError("invalid roster or cap")
    expected = dict(roster)
    actual = {item.key: item.decision_at for item in pairs}
    if (
        len(expected) != len(roster) or len(actual) != len(pairs) or expected != actual
        or any(not key or not _integer(at, low=0, high=10**19) for key, at in roster)
    ):
        raise ValueError("roster mismatch")
    values: list[int] = []
    unknown = clipped = count = 0
    for item in pairs:
        if window.train_start <= item.decision_at < window.train_end:
            # Training evidence must be fully received before the embargo begins.
            if (
                item.outcome_received_at is None
                or item.outcome_received_at > window.holdout_start - window.embargo
                or item.baseline_gross is None or item.challenger_gross is None
            ):
                raise ValueError("training outcome not admitted before embargo")
            continue
        if not window.holdout_start <= item.decision_at < window.holdout_end:
            raise ValueError("decision outside frozen windows")
        count += 1
        if (
            item.outcome_received_at is None or item.outcome_received_at > window.report_at
            or item.baseline_gross is None or item.challenger_gross is None
        ):
            unknown += 1
            continue
        delta = (
            item.challenger_gross - item.challenger_cost
            - item.baseline_gross + item.baseline_cost
        )
        bounded = max(-contrast_cap, min(contrast_cap, delta))
        clipped += int(bounded != delta)
        values.append(bounded)
    if not count:
        raise ValueError("empty holdout")
    total = sum(values)
    return Cohort(
        count, len(values), unknown, clipped,
        str(Fraction(total - unknown * contrast_cap, count)),
        str(Fraction(total + unknown * contrast_cap, count)),
        str(Fraction(total, count)) if unknown == 0 else None,
    )


@dataclass(frozen=True, slots=True)
class Exposure:
    key: str
    group: str
    signed_cents: int

    def __post_init__(self) -> None:
        if (
            not self.key or not self.group
            or not _integer(self.signed_cents, low=-10**15, high=10**15)
        ):
            raise ValueError("invalid linear exposure")


def review_exposure(
    positions: tuple[Exposure, ...], shocks_bps: tuple[tuple[str, int], ...],
) -> dict[str, object]:
    """Exact linear hypothetical shock, not derivative pricing or a margin model."""
    if not 1 <= len(positions) <= 10_000 or len({x.key for x in positions}) != len(positions):
        raise ValueError("invalid exposure roster")
    shocks = dict(shocks_bps)
    if (
        len(shocks) != len(shocks_bps)
        or shocks.keys() != {x.group for x in positions}
        or any(not _integer(x, low=-10_000, high=10_000) for x in shocks.values())
    ):
        raise ValueError("complete unique shock coverage required")
    gross = sum(abs(x.signed_cents) for x in positions)
    net = sum(x.signed_cents for x in positions)
    grouped: dict[str, int] = {}
    scenario = Fraction(0)
    for item in positions:
        grouped[item.group] = grouped.get(item.group, 0) + abs(item.signed_cents)
        scenario += Fraction(item.signed_cents * shocks[item.group], 10_000)
    return {
        "gross_cents": gross,
        "net_cents": net,
        "group_gross_cents": dict(sorted(grouped.items())),
        "group_gross_fraction": {
            key: str(Fraction(value, gross)) if gross else None
            for key, value in sorted(grouped.items())
        },
        "linear_shock_cents": str(scenario),
        "scope": "HYPOTHETICAL_LINEAR_ONLY",
    }


def run_synthetic() -> dict[str, object]:
    window = Window(0, 10, 20, 30, 40, 5)
    pairs = (
        Pair("train", 5, 4, 12, 100, 110, 1, 2),
        Pair("a", 21, 20, 31, 100, 140, 5, 15),
        Pair("b", 22, 21, None, None, None, 0, 0),
        Pair("c", 23, 22, 32, 0, 500, 0, 0),
    )
    roster = tuple((row.key, row.decision_at) for row in pairs)
    cohort = review_pairs(window, roster, pairs, 100)
    positions = (Exposure("p1", "a", 100_000), Exposure("p2", "a", -40_000),
                 Exposure("p3", "b", 60_000))
    shocks = (("a", -500), ("b", -1000))
    exposure = review_exposure(positions, shocks)
    inputs = {
        "window": asdict(window), "roster": roster,
        "pairs": [asdict(row) for row in pairs], "contrast_cap": 100,
        "positions": [asdict(row) for row in positions], "shocks": shocks,
    }
    encoded = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    body = {
        "input_sha256": hashlib.sha256(encoded).hexdigest(),
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "cohort": asdict(cohort),
        "exposure": exposure,
        "passed": (
            cohort == Cohort(3, 2, 1, 1, "10", "230/3", None)
            and exposure["gross_cents"] == 200_000
            and exposure["net_cents"] == 120_000
            and exposure["linear_shock_cents"] == "-9000"
        ),
    }
    data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return {**body, "report_sha256": hashlib.sha256(data).hexdigest()}


def main() -> None:
    report = run_synthetic()
    print(json.dumps(report, sort_keys=True))
    if report["passed"] is not True:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
