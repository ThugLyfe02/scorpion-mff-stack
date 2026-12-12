"""Reconstruct a descriptive resource frontier from pinned Atlas raw observations.

Only comparable, behaviorally identical workload pairs enter the frontier.
This is not independent measurement custody or a deployment qualification.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from .aegis_arena import _pin
from .aegis_compression_atlas import STRATA, workload
from .aegis_compression_lab import reference, shared_features
from .aegis_science import _digest
from .aegis_singularity import _p99
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Point:
    implementation: str
    cpu_ns: int
    p99_ns: int
    slower_pairs: int
    admissible: bool
    dominated: bool


@dataclass(frozen=True, slots=True)
class Frontier:
    stratum: str
    observations: int
    median_paired_cpu_saving: float
    points: tuple[Point, ...]
    review_choice: str


@dataclass(frozen=True, slots=True)
class FrontierReport:
    atlas_sha256: str
    strata: tuple[Frontier, ...]
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    verifies_measurement_authenticity: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def review_frontier(path: Path, pin: str) -> FrontierReport:
    data = _pin(path, pin, 4 << 20)
    _fields(data, {"implementation_sha256", "host_sha256", "strata", "pairs", "all_equal",
                   "report_sha256", "authority", "authorizes_orders", "authorizes_promotion",
                   "certifies_economic_value"})
    if data["authority"] != "SYNTHETIC_OFFLINE_BENCHMARK_ONLY" or any(
        data[k] is not False for k in ("authorizes_orders", "authorizes_promotion",
                                      "certifies_economic_value")
    ):
        raise ValueError("frontier authority")
    for k in ("implementation_sha256", "host_sha256", "report_sha256"):
        _digest(_text(data[k]))
    if not isinstance(data["pairs"], list) or not 500 <= len(data["pairs"]) <= 1280:
        raise ValueError("frontier pair bound")
    grouped: dict[str, list[dict[str, object]]] = {name: [] for name in STRATA}
    for row in data["pairs"]:
        _fields(row, {"stratum", "workload_sha256", "reference_sha256", "candidate_sha256",
                      "reference_first", "reference_cpu_ns", "candidate_cpu_ns",
                      "reference_wall_ns", "candidate_wall_ns", "slots"})
        name = _text(row["stratum"])
        if name not in grouped:
            raise ValueError("frontier unknown stratum")
        grouped[name].append(row)
    reports = []
    sizes = {len(rows) for rows in grouped.values()}
    if len(sizes) != 1 or not 100 <= next(iter(sizes)) <= 256:
        raise ValueError("frontier incomplete roster")
    for name, rows in grouped.items():
        a_cpu: list[int] = []
        b_cpu: list[int] = []
        a_wall: list[int] = []
        b_wall: list[int] = []
        equal = True
        for i, row in enumerate(rows):
            work = workload(i+4, name)
            if (row["workload_sha256"] != stable_hash(work)
                    or row["reference_first"] is not (i%2 == 0)
                    or row["slots"] != len(work.arms)*len(work.rows)):
                raise ValueError("frontier workload roster mismatch")
            expected_a = stable_hash(reference(work))
            expected_b = stable_hash(shared_features(work))
            if row["reference_sha256"] != expected_a or row["candidate_sha256"] != expected_b:
                raise ValueError("frontier output reconstruction mismatch")
            equal = equal and expected_a == expected_b
            for key, dest in (("reference_cpu_ns", a_cpu), ("candidate_cpu_ns", b_cpu),
                              ("reference_wall_ns", a_wall), ("candidate_wall_ns", b_wall)):
                value = row[key]
                if type(value) is not int or not 1 <= value <= 60_000_000_000:
                    raise ValueError("frontier measurement bound")
                dest.append(value)
        a99, b99 = _p99(a_wall), _p99(b_wall)
        assert a99 is not None and b99 is not None
        a_total, b_total = sum(a_cpu), sum(b_cpu)
        slower = sum(b > a for a, b in zip(a_cpu, b_cpu, strict=True))
        a_dominated = equal and b_total <= a_total and b99 <= a99 and (
            b_total < a_total or b99 < a99
        )
        b_dominated = not equal or (a_total <= b_total and a99 <= b99 and (
            a_total < b_total or a99 < b99
        ))
        # Require material CPU improvement and no observed tail regression for a proposal.
        choice = "SHARED_REVIEW" if equal and b_total <= 0.9*a_total and b99 <= a99 else (
            "REFERENCE"
        )
        reports.append(Frontier(
            name, len(rows), statistics.median(
                1-b/a for a, b in zip(a_cpu, b_cpu, strict=True)
            ),
            (Point("REFERENCE", a_total, a99, len(rows)-slower, True, a_dominated),
             Point("SHARED", b_total, b99, slower, equal, b_dominated)), choice,
        ))
    material = (pin, tuple(reports))
    return FrontierReport(*material, stable_hash(("resource-frontier-v1", material)))
