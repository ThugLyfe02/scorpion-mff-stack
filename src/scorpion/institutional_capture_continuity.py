"""Predeclared capture observation windows with point-in-time availability.

This is a private observation coverage diagnostic, not vendor uptime, a
complete market tape, a trusted timestamp, or a trading eligibility gate.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from typing import Any

from .execution_meta_labels import _fields
from .institutional_capture_research import _read_reviewed
from .institutional_filings import MAX_NS
from .institutional_twin_calibration import CaptureSource
from .market_intelligence_assets import digest, integer, opaque
from .provenance import stable_hash

INPUT = "scorpion.capture-continuity-input.v1"
MAX_WINDOWS = 512
MAX_SOURCES = 16
MAX_EVENT_VISITS = 2_000_000
KINDS = ("QUOTE", "PRINT", "BOOK")


def assess(sources: dict[str, CaptureSource], plan: dict[str, Any], *,
           as_of_ns: int) -> dict[str, Any]:
    """Evaluate all elapsed planned windows, including empty or late windows.

    Each required kind counts distinct event timestamps rather than raw records
    to avoid rewarding revisions, duplicates or bursts as continuous coverage.
    Effective availability is max(receipt, review); late reviews remain late.
    No market calendar or coverage beyond the declared windows is inferred.
    """
    _fields(plan, {"schema", "authority", "frozen_ns", "data_class", "windows"})
    if (plan["schema"], plan["authority"]) != (
            "scorpion.capture-continuity-plan.v1", "RESEARCH_ONLY"):
        raise ValueError("capture continuity scope")
    clock = integer(as_of_ns, 1, MAX_NS)
    freeze = integer(plan["frozen_ns"], 1, clock)
    if plan["data_class"] not in ("SYNTHETIC", "DECLARED_ENTITLED"):
        raise ValueError("capture continuity evidence class")
    if (not isinstance(plan["windows"], list) or not 1 <= len(plan["windows"]) <= MAX_WINDOWS
            or not 1 <= len(sources) <= MAX_SOURCES):
        raise ValueError("capture continuity roster bound")
    seen: set[str] = set()
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    scopes: dict[tuple[str, str, str], list[tuple[int, int]]] = defaultdict(list)
    for window in plan["windows"]:
        _fields(window, {"identity", "policy_sha256", "start_ns", "end_ns", "deadline_ns",
                         "requirements"})
        identity = opaque(window["identity"])
        pin = digest(window["policy_sha256"])
        source = sources.get(pin)
        if identity in seen or source is None:
            raise ValueError("capture continuity duplicate or foreign window")
        seen.add(identity)
        policy = source.policy
        if source.policy_pin != pin or policy["data_class"] != plan["data_class"]:
            raise ValueError("capture continuity source class or pin")
        start = integer(window["start_ns"], max(freeze+1, policy["valid_from_ns"]), MAX_NS)
        end = integer(window["end_ns"], start+1, min(clock, policy["valid_until_ns"]))
        integer(window["deadline_ns"], end, min(clock, policy["valid_until_ns"]))
        req = window["requirements"]
        if not isinstance(req, dict) or not req or not set(req) <= set(KINDS):
            raise ValueError("capture continuity required event kinds")
        for rule in req.values():
            _fields(rule, {"minimum_distinct_times", "maximum_silence_ns",
                           "maximum_availability_delay_ns"})
            integer(rule["minimum_distinct_times"], 1, 100_000)
            integer(rule["maximum_silence_ns"], 1, end-start)
            integer(rule["maximum_availability_delay_ns"], 1, MAX_NS)
        scopes[(policy["dataset"], policy["stream"], policy["instrument"])].append((start, end))
        by_source[pin].append(window)
    if set(by_source) != set(sources):
        raise ValueError("capture continuity unused source")
    for intervals in scopes.values():
        intervals.sort()
        if any(b[0] < a[1] for a, b in zip(intervals, intervals[1:], strict=False)):
            raise ValueError("capture continuity overlapping declared scope")
    rows: list[dict[str, Any]] = []
    admissions: list[dict[str, Any]] = []
    work = 0
    for pin, windows in sorted(by_source.items()):
        source = sources[pin]
        admission, prints, quotes, books = _read_reviewed(
            source.journal, source.policy, pin, source.external_head, clock)
        # Exclude cancelled and revised prints from the coverage count; a
        # correction is not an additional contemporaneous observation.
        events = {
            "PRINT": sorted((p.event_ns, p.known_ns) for p in prints
                            if p.revision == 0 and not p.cancelled),
            "QUOTE": sorted((q.event_ns, q.known_ns) for q in quotes),
            "BOOK": sorted((b.event_ns, b.known_ns) for b in books if b.action != "RESET"),
        }
        admissions.append({"policy_sha256": pin, "capture_head": source.external_head,
                           "admission_sha256": admission["report_sha256"]})
        for window in sorted(windows, key=lambda w: w["start_ns"]):
            start, end, deadline = window["start_ns"], window["end_ns"], window["deadline_ns"]
            checks: list[dict[str, Any]] = []
            for kind, rule in sorted(window["requirements"].items()):
                pairs = events[kind]
                lo, hi = bisect_left(pairs, (start, 0)), bisect_left(pairs, (end, 0))
                work += hi-lo
                if work > MAX_EVENT_VISITS:
                    raise ValueError("capture continuity work bound")
                current = pairs[lo:hi]
                on_time = {event for event, known in current if known <= deadline
                           and known-event <= rule["maximum_availability_delay_ns"]}
                ordered = [start, *sorted(on_time), end]
                longest = max(b-a for a, b in zip(ordered, ordered[1:], strict=False))
                passed = (len(on_time) >= rule["minimum_distinct_times"]
                          and longest <= rule["maximum_silence_ns"])
                checks.append({"kind": kind, "observed_records": len(current),
                               "timely_distinct_timestamps": len(on_time),
                               "late_or_delayed_records": sum(
                                   known > deadline or
                                   known-event > rule["maximum_availability_delay_ns"]
                                   for event, known in current),
                               "maximum_observed_silence_ns": longest, "passed": passed})
            rows.append({"window": window["identity"], "policy_sha256": pin,
                         "start_ns": start, "end_ns": end, "deadline_ns": deadline,
                         "checks": checks, "passed": all(c["passed"] for c in checks)})
    passed = sum(row["passed"] for row in rows)
    result = {"schema": "scorpion.capture-continuity-report.v1", "authority": "RESEARCH_ONLY",
              "plan_sha256": stable_hash(plan), "as_of_ns": clock,
              "data_class": plan["data_class"], "admissions": admissions,
              "planned_windows": len(rows), "passing_windows": passed,
              "rows": rows, "status": "ALL_DECLARED_WINDOWS_PASS" if passed == len(rows)
              else "REVIEW_REQUIRED", "vendor_uptime_verified": False,
              "market_coverage_complete": False, "trusted_timestamp_verified": False,
              "source_authenticity_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False, "authorizes_redistribution": False}
    return {**result, "report_sha256": stable_hash(result)}
