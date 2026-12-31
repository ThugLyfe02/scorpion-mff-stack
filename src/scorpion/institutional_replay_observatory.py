"""Scheduled replay coverage with explicit pending and missed windows."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .execution_meta_labels import _fields
from .institutional_capture_continuity import KINDS, MAX_SOURCES, MAX_WINDOWS, assess
from .institutional_filings import MAX_NS
from .institutional_twin_calibration import CaptureSource
from .market_intelligence_assets import digest, integer, opaque
from .provenance import stable_hash

INPUT = "scorpion.replay-observatory-input.v1"


def observe(plan: dict[str, Any], sources: dict[str, CaptureSource], *,
            plan_pin: str, as_of_ns: int) -> dict[str, Any]:
    _fields(plan, {"schema", "authority", "frozen_ns", "data_class", "windows"})
    if (plan["schema"], plan["authority"], stable_hash(plan)) != (
            "scorpion.capture-continuity-plan.v1", "RESEARCH_ONLY", digest(plan_pin)):
        raise ValueError("observatory schedule pin")
    clock = integer(as_of_ns, 1, MAX_NS)
    frozen = integer(plan["frozen_ns"], 1, clock)
    if plan["data_class"] not in ("SYNTHETIC", "DECLARED_ENTITLED"):
        raise ValueError("observatory data class")
    windows = plan["windows"]
    if not isinstance(windows, list) or not 1 <= len(windows) <= MAX_WINDOWS:
        raise ValueError("observatory window roster")
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ids = set()
    for w in windows:
        _fields(w, {"identity", "policy_sha256", "start_ns", "end_ns", "deadline_ns", "requirements"})
        ident, pin = opaque(w["identity"]), digest(w["policy_sha256"])
        if ident in ids:
            raise ValueError("observatory duplicate window")
        ids.add(ident)
        start = integer(w["start_ns"], frozen+1, MAX_NS)
        end = integer(w["end_ns"], start+1, MAX_NS)
        integer(w["deadline_ns"], end, MAX_NS)
        req = w["requirements"]
        if not isinstance(req, dict) or not req or not set(req) <= set(KINDS):
            raise ValueError("observatory required kinds")
        for rule in req.values():
            _fields(rule, {"minimum_distinct_times", "maximum_silence_ns",
                           "maximum_availability_delay_ns"})
            integer(rule["minimum_distinct_times"], 1, 100_000)
            integer(rule["maximum_silence_ns"], 1, end-start)
            integer(rule["maximum_availability_delay_ns"], 1, MAX_NS)
        grouped[pin].append(w)
    if len(grouped) > MAX_SOURCES or set(sources)-set(grouped):
        raise ValueError("observatory source roster")
    scopes: dict[tuple[str, str, str], list[tuple[int, int]]] = defaultdict(list)
    for pin, group in grouped.items():
        intervals = sorted((w["start_ns"], w["end_ns"]) for w in group)
        if any(b[0] < a[1] for a, b in zip(intervals, intervals[1:], strict=False)):
            raise ValueError("observatory overlapping windows")
        source = sources.get(pin)
        if source:
            if (source.policy_pin != pin or stable_hash(source.policy) != pin
                    or source.policy["data_class"] != plan["data_class"]):
                raise ValueError("observatory capture pin")
            for w in group:
                integer(w["start_ns"], source.policy["valid_from_ns"],
                        source.policy["valid_until_ns"])
                integer(w["deadline_ns"], w["end_ns"], source.policy["valid_until_ns"])
            scopes[(source.policy["dataset"], source.policy["stream"],
                    source.policy["instrument"])].extend(intervals)
    for intervals in scopes.values():
        intervals.sort()
        if any(b[0] < a[1] for a, b in zip(intervals, intervals[1:], strict=False)):
            raise ValueError("observatory overlapping source scope")
    elapsed = [w for w in windows if w["deadline_ns"] <= clock and w["policy_sha256"] in sources]
    child = None
    if elapsed:
        child = assess({w["policy_sha256"]: sources[w["policy_sha256"]] for w in elapsed},
                       {**plan, "windows": elapsed}, as_of_ns=clock)
    observed = {} if child is None else {row["window"]: row for row in child["rows"]}
    rows = []
    for w in sorted(windows, key=lambda x: (x["start_ns"], x["identity"])):
        row = observed.get(w["identity"])
        state = ("PENDING" if w["deadline_ns"] > clock else "MISSING_SOURCE" if row is None
                 else "PASS" if row["passed"] else "MISSED_COVERAGE")
        rows.append({"window": w["identity"], "policy_sha256": w["policy_sha256"],
                     "deadline_ns": w["deadline_ns"], "state": state, "coverage": row})
    counts = {state: sum(row["state"] == state for row in rows)
              for state in ("PENDING", "MISSING_SOURCE", "PASS", "MISSED_COVERAGE")}
    result = {"schema": "scorpion.replay-observatory.v1", "authority": "RESEARCH_ONLY",
              "schedule_sha256": plan_pin, "as_of_ns": clock, "counts": counts, "rows": rows,
              "coverage_report_sha256": None if child is None else child["report_sha256"],
              "status": "REVIEW_REQUIRED" if counts["MISSING_SOURCE"] or counts["MISSED_COVERAGE"]
              else "PENDING" if counts["PENDING"] else "DECLARED_WINDOWS_PASS",
              "continuous_deployment_verified": False, "vendor_uptime_verified": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
