"""Credential-free, deterministic synthetic qualification; never an execution gate."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import permutations, product

from .hive_counterfactual import DelayResult, MarkStudy, Quote, delay_grid, paired_delta
from .hive_operations import LabTarget, LabTask, stage_lab
from .hive_paper_audit import Action, Event, Intent, Observation, State, audit

MODULES = (
    "CIRCUIT", "PARALLAX", "TEMPEST", "CHRONOS_X",
    "SPECTRUM", "ECHO", "NEMESIS", "FOUNDRY",
)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
AGE = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class Check:
    module: str
    case: str
    expected: str
    observed: str

    @property
    def passed(self) -> bool:
        return self.observed == self.expected


@dataclass(frozen=True, slots=True)
class Cohort:
    group: str
    total: int
    known: int
    mean: Decimal | None


def summarize_synthetic(
    roster: tuple[tuple[str, str], ...], marks: tuple[DelayResult, ...],
) -> tuple[Cohort, ...]:
    """Fixed descriptive groups; suppress means when a group has missing marks."""
    groups = dict(roster)
    indexed = {item.observation_id: item for item in marks}
    if not groups or len(groups) != len(roster) or len(indexed) != len(marks):
        raise ValueError("unique nonempty roster required")
    if indexed.keys() != groups.keys() or any(not key or not group for key, group in roster):
        raise ValueError("roster mismatch")
    buckets: dict[str, list[Decimal | None]] = {}
    for key, group in roster:
        result = indexed[key]
        mark = result.net_mark
        if mark is not None and (not mark.is_finite() or result.status != "QUOTE_MARK_ONLY"):
            raise ValueError("invalid observed mark")
        if mark is None and result.status == "QUOTE_MARK_ONLY":
            raise ValueError("missing observed mark")
        buckets.setdefault(group, []).append(mark)
    summaries: list[Cohort] = []
    for group, values in sorted(buckets.items()):
        known = [v for v in values if v is not None]
        mean = sum(known, Decimal(0)) / len(values) if len(known) == len(values) else None
        summaries.append(Cohort(group, len(values), len(known), mean))
    return tuple(summaries)


def _circuit() -> tuple[Check, ...]:
    checks = []
    for bits in product((False, True), repeat=4):
        owned, offline, no_credentials, no_broker = bits
        target = LabTarget("fixture", owned, offline, no_credentials, no_broker)
        try:
            observed = stage_lab(
                target, LabTask.SYNTHETIC_FAULT_REPLAY, "a" * 64, frozenset({"fixture"}),
            ).disposition
        except ValueError:
            observed = "BLOCKED"
        checks.append(Check(
            "CIRCUIT", "scope_" + "".join(str(int(b)) for b in bits),
            "REVIEW_ONLY" if all(bits) else "BLOCKED", observed,
        ))
    return tuple(checks)


def _event(i: int, action: Action, quantity: int = 0) -> Event:
    return Event(i, f"event-{i}", "fixture", action, quantity)


def _lifecycle() -> tuple[Check, ...]:
    intent = (Intent("fixture", 5),)
    completed = (Observation("fixture", State.FILLED, 5),)
    cancelled = (Observation("fixture", State.CANCELLED, 2),)
    full = (_event(1, Action.ACCEPT), _event(2, Action.FILL, 5))
    checks = [
        Check("PARALLAX", "matched", "MATCHED", audit(intent, full, completed).reason),
        Check("PARALLAX", "missing_snapshot", "SNAPSHOT_ROSTER_MISMATCH",
              audit(intent, full, ()).reason),
        Check("PARALLAX", "wrong_terminal", "SNAPSHOT_STATE_MISMATCH",
              audit(intent, full, cancelled).reason),
        Check("TEMPEST", "gap", "SEQUENCE_GAP_OR_REORDER",
              audit(intent, (full[0], replace(full[1], sequence=3)), completed).reason),
        Check("TEMPEST", "overfill", "OVERFILL",
              audit(intent, (full[0], _event(2, Action.FILL, 6)), completed).reason),
        Check("TEMPEST", "interrupted", "UNRESOLVED_ORDER",
              audit(intent, full[:1], completed).reason),
        Check("TEMPEST", "retry", "1",
              str(audit(intent, (*full, replace(full[1], sequence=3)), completed).duplicates)),
    ]
    actions = (Action.ACCEPT, Action.FILL, Action.CANCEL_REQUEST, Action.CANCEL_CONFIRMED)
    # Explicit independent truth table: accept first, confirmation last,
    # and partial fill either before or after the cancellation request.
    for ordering in permutations(actions):
        events = tuple(
            _event(i, action, 2 if action == Action.FILL else 0)
            for i, action in enumerate(ordering, 1)
        )
        valid = ordering[0] == Action.ACCEPT and ordering[-1] == Action.CANCEL_CONFIRMED
        result = audit(intent, events, cancelled)
        checks.append(Check(
            "TEMPEST", "/".join(ordering), "MATCHED_SYNTHETIC" if valid else "BLOCKED",
            result.disposition,
        ))
    return tuple(checks)


def _quote(at: int, bid: str, ask: str, size: int = 5) -> Quote:
    time = NOW + timedelta(seconds=at)
    return Quote("fixture", time, time, Decimal(bid), Decimal(ask), size, size)


def _research() -> tuple[Check, ...]:
    study = MarkStudy(
        "fixture", "obs-1", NOW, NOW + timedelta(seconds=10), 100, 1, Decimal("2"),
    )
    quotes = (_quote(0, "1", "1.1"), _quote(4, "1.2", "1.3"), _quote(10, "1.5", "1.6"))
    baseline, delayed, missing = delay_grid(study, quotes, (0, 4, 7), AGE)
    roster = (("obs-1", "fixture-calm"), ("obs-2", "fixture-stress"))
    unknown = replace(missing, observation_id="obs-2")
    cohorts = summarize_synthetic(roster, (baseline, unknown))
    paired = paired_delta((baseline,), (delayed,))
    missing_pair = paired_delta((baseline,), (missing,))
    checks = [
        Check("CHRONOS_X", "immediate_mark", "38.0", str(baseline.net_mark)),
        Check("CHRONOS_X", "later_mark", "18.0", str(delayed.net_mark)),
        Check("CHRONOS_X", "unobserved_window", "MISSING_QUOTE", missing.status),
        Check("SPECTRUM", "complete_group", "1/1:38.0",
              f"{cohorts[0].known}/{cohorts[0].total}:{cohorts[0].mean}"),
        Check("SPECTRUM", "missing_group", "0/1:None",
              f"{cohorts[1].known}/{cohorts[1].total}:{cohorts[1].mean}"),
        Check("ECHO", "paired_change", "-20.0", str(paired.mean_delta)),
        Check("ECHO", "incomplete_pair", "1:None",
              f"{missing_pair.unknown}:{missing_pair.mean_delta}"),
    ]
    wider = (replace(quotes[0], ask=Decimal("1.2")), *quotes[1:])
    stressed = delay_grid(replace(study, round_trip_fee=Decimal("5")), wider, (0,), AGE)[0]
    thin = delay_grid(study, (replace(quotes[0], ask_size=0), *quotes[1:]), (0,), AGE)[0]
    # Receipt arrives after decision, even though the event timestamp is earlier.
    late = replace(quotes[0], receipt=NOW + timedelta(seconds=2))
    unavailable = delay_grid(study, (late, *quotes[1:]), (0,), AGE)[0]
    checks.extend((
        Check("NEMESIS", "wider_spread_and_fees", "25.0", str(stressed.net_mark)),
        Check("NEMESIS", "insufficient_displayed_depth", "INSUFFICIENT_SIZE", thin.status),
        Check("NEMESIS", "late_quote", "MISSING_QUOTE", unavailable.status),
    ))
    return tuple(checks)


def _digest(checks: tuple[Check, ...]) -> str:
    encoded = json.dumps([asdict(check) for check in checks], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def regression_ids(checks: tuple[Check, ...]) -> tuple[str, ...]:
    """Stable review identifiers for failed assertions; no self-modifying code."""
    return tuple(
        _digest((check,)) for check in checks if not check.passed
    )


def _foundry() -> tuple[Check, ...]:
    fixture = Check("TEMPEST", "fixture-regression", "BLOCKED", "MATCHED")
    ids = regression_ids((fixture,))
    mutated = replace(fixture, observed="DIFFERENT")
    return (
        Check("FOUNDRY", "failed_case_retained", "1", str(len(ids))),
        Check("FOUNDRY", "deterministic_id", "True", str(ids == regression_ids((fixture,)))),
        Check("FOUNDRY", "mutation_changes_id", "True",
              str(ids != regression_ids((mutated,)))),
        Check("FOUNDRY", "passing_case_not_incident", "0",
              str(len(regression_ids((replace(fixture, observed="BLOCKED"),))))),
    )


def run_qualification() -> dict[str, object]:
    """Fixed fixtures only; no credentials, external input, transport or orders."""
    checks = (*_circuit(), *_lifecycle(), *_research(), *_foundry())
    identities = {(c.module, c.case) for c in checks}
    if len(identities) != len(checks) or {c.module for c in checks} != set(MODULES):
        raise RuntimeError("incomplete or duplicate qualification roster")
    failures = regression_ids(checks)
    return {
        "schema": "hive-qualification-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "passed": len(checks) - len(failures),
        "failed": len(failures),
        "total": len(checks),
        "modules": {
            module: {
                "passed": sum(c.passed for c in checks if c.module == module),
                "total": sum(c.module == module for c in checks),
            }
            for module in MODULES
        },
        "checks": [asdict(c) | {"passed": c.passed} for c in checks],
        "regression_ids": failures,
        "evidence_digest": _digest(checks),
    }


def main() -> None:
    report = run_qualification()
    print(json.dumps(report, sort_keys=True))
    if report["failed"] != 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
