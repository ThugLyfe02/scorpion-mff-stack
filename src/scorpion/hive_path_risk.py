"""Review-only risk metrics on frozen hypothetical repricing and equity paths."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from fractions import Fraction

MAX = 10**15


@dataclass(frozen=True, slots=True)
class EquityMark:
    at: int
    cents: int | None

    def __post_init__(self) -> None:
        if type(self.at) is not int or self.at < 0:
            raise ValueError("invalid mark clock")
        if self.cents is not None and (
            type(self.cents) is not int or not 0 <= self.cents <= MAX
        ):
            raise ValueError("invalid positive-equity mark")


@dataclass(frozen=True, slots=True)
class Drawdown:
    count: int
    missing: int
    max_cents: int | None
    max_fraction: str | None


def drawdown(roster: tuple[int, ...], marks: tuple[EquityMark, ...]) -> Drawdown:
    """Cashflow-adjusted equity is caller-supplied. Missing marks suppress path metrics."""
    if (
        not 2 <= len(roster) <= 100_000 or roster != tuple(m.at for m in marks)
        or any(type(at) is not int for at in roster)
        or any(a >= b for a, b in zip(roster, roster[1:], strict=False))
    ):
        raise ValueError("ordered frozen equity path required")
    missing = sum(m.cents is None for m in marks)
    if missing:
        return Drawdown(len(marks), missing, None, None)
    peak = 0
    absolute = 0
    relative = Fraction(0)
    for mark in marks:
        assert mark.cents is not None
        peak = max(peak, mark.cents)
        if peak > 0:
            absolute = max(absolute, peak - mark.cents)
            relative = max(relative, Fraction(peak - mark.cents, peak))
    if peak == 0:
        return Drawdown(len(marks), 0, 0, None)
    return Drawdown(len(marks), 0, absolute, str(relative))


@dataclass(frozen=True, slots=True)
class Reprice:
    instrument: str
    signed_quantity: int
    base_cents: int
    stressed_cents: int | None
    multiplier: int

    def __post_init__(self) -> None:
        if (
            not self.instrument or type(self.signed_quantity) is not int
            or not -10**6 <= self.signed_quantity <= 10**6 or self.signed_quantity == 0
            or type(self.multiplier) is not int or not 1 <= self.multiplier <= 10**6
            or type(self.base_cents) is not int or not 0 <= self.base_cents <= MAX
            or (self.stressed_cents is not None and (
                type(self.stressed_cents) is not int or not 0 <= self.stressed_cents <= MAX
            ))
        ):
            raise ValueError("invalid supplied reprice")


def scenario_pnl(roster: tuple[str, ...], rows: tuple[Reprice, ...]) -> dict[str, object]:
    """Aggregate supplied scenario reprices; no assumption of linear option sensitivity."""
    keys = set(roster)
    if (
        not 1 <= len(roster) <= 10_000 or len(keys) != len(roster)
        or len(rows) != len(roster) or {row.instrument for row in rows} != keys
    ):
        raise ValueError("incomplete or conflicting scenario roster")
    missing = sum(row.stressed_cents is None for row in rows)
    if missing:
        return {"roster": len(rows), "missing": missing, "pnl_cents": None}
    gains = []
    for row in rows:
        assert row.stressed_cents is not None
        gains.append(
            (row.stressed_cents - row.base_cents) * row.signed_quantity * row.multiplier
        )
    return {
        "roster": len(rows), "missing": 0, "pnl_cents": sum(gains),
        "gross_adverse_cents": sum(-gain for gain in gains if gain < 0),
    }


def run_synthetic() -> dict[str, object]:
    marks = (EquityMark(1, 100_000), EquityMark(2, 120_000),
             EquityMark(3, 90_000), EquityMark(4, 105_000))
    path = drawdown((1, 2, 3, 4), marks)
    rows = (Reprice("fixture-a", 2, 100, 40, 100),
            Reprice("fixture-b", -1, 200, 300, 100))
    pnl = scenario_pnl(("fixture-a", "fixture-b"), rows)
    body = {
        "schema": "hive-path-risk-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "input_sha256": hashlib.sha256(json.dumps(
            [list(map(asdict, marks)), list(map(asdict, rows))], sort_keys=True,
            separators=(",", ":"),
        ).encode()).hexdigest(),
        "drawdown": asdict(path),
        "scenario": pnl,
        "passed": path == Drawdown(4, 0, 30_000, "1/4") and pnl["pnl_cents"] == -22_000,
    }
    return {**body, "report_sha256": hashlib.sha256(json.dumps(
        body, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()}


def main() -> None:
    report = run_synthetic()
    print(json.dumps(report, sort_keys=True))
    if report["passed"] is not True:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
