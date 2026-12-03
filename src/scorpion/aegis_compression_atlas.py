"""Singularity workload atlas: measure where an optimization helps or hurts.

Fixed synthetic workload strata, including negative controls. Timings are
descriptive, host-specific, and never confer economic or execution authority.
"""
from __future__ import annotations

import hashlib
import platform
import statistics
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .aegis_compression_lab import Workload, fixture, reference, shared_features
from .aegis_singularity import _p99
from .provenance import stable_hash

STRATA = ("DENSE_REUSE", "SPARSE_REUSE", "NO_REUSE", "RANDOM_ONLY", "MISSING_HEAVY")


def workload(index: int, stratum: str) -> Workload:
    base = fixture(index)
    if stratum == "DENSE_REUSE":
        return base
    if stratum == "SPARSE_REUSE":
        return replace(base, arms=base.arms[:12]+base.arms[-4:])
    if stratum == "NO_REUSE":
        arms = tuple(replace(a, lookback=i+1) for i, a in enumerate(base.arms[:48]))
        return replace(base, arms=arms+base.arms[-4:])
    if stratum == "RANDOM_ONLY":
        return replace(base, arms=tuple(replace(a, kind="RANDOM") for a in base.arms))
    if stratum == "MISSING_HEAVY":
        return replace(base, rows=tuple(None if i%2 else row for i, row in enumerate(base.rows)))
    raise ValueError("unknown compression stratum")


@dataclass(frozen=True, slots=True)
class AtlasPair:
    stratum: str
    workload_sha256: str
    reference_sha256: str
    candidate_sha256: str
    reference_first: bool
    reference_cpu_ns: int
    candidate_cpu_ns: int
    reference_wall_ns: int
    candidate_wall_ns: int
    slots: int


@dataclass(frozen=True, slots=True)
class Stratum:
    name: str
    pairs: int
    decision_slots: int
    all_equal: bool
    cpu_saving_fraction: float
    median_paired_cpu_saving_fraction: float
    reference_p99_ns: int | None
    candidate_p99_ns: int | None
    candidate_slower_pairs: int


@dataclass(frozen=True, slots=True)
class Atlas:
    implementation_sha256: str
    host_sha256: str
    strata: tuple[Stratum, ...]
    pairs: tuple[AtlasPair, ...]
    all_equal: bool
    report_sha256: str
    authority: str = "SYNTHETIC_OFFLINE_BENCHMARK_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    certifies_economic_value: bool = False


def _measure(work: Workload, candidate: bool) -> tuple[str, int, int]:
    start_cpu = time.process_time_ns()
    start_wall = time.perf_counter_ns()
    result = shared_features(work) if candidate else reference(work)
    wall = time.perf_counter_ns()-start_wall
    cpu = time.process_time_ns()-start_cpu
    return stable_hash(result), cpu, wall


def run_atlas(samples: int = 100) -> Atlas:
    if type(samples) is not int or not 100 <= samples <= 256:
        raise ValueError("atlas sample bound")
    pairs = []
    summaries = []
    for name in STRATA:
        for i in range(4):
            warm = workload(i, name)
            reference(warm)
            shared_features(warm)
        rows = []
        for i in range(samples):
            work = workload(i+4, name)
            if i%2 == 0:
                a, ac, aw = _measure(work, False)
                b, bc, bw = _measure(work, True)
            else:
                b, bc, bw = _measure(work, True)
                a, ac, aw = _measure(work, False)
            rows.append(AtlasPair(name, stable_hash(work), a, b, i%2 == 0,
                                  ac, bc, aw, bw, len(work.arms)*len(work.rows)))
        pairs.extend(rows)
        summaries.append(Stratum(
            name, len(rows), sum(p.slots for p in rows),
            all(p.reference_sha256 == p.candidate_sha256 for p in rows),
            1-sum(p.candidate_cpu_ns for p in rows)/max(1, sum(p.reference_cpu_ns for p in rows)),
            statistics.median(1-p.candidate_cpu_ns/max(1, p.reference_cpu_ns) for p in rows),
            _p99([p.reference_wall_ns for p in rows]), _p99([p.candidate_wall_ns for p in rows]),
            sum(p.candidate_cpu_ns > p.reference_cpu_ns for p in rows),
        ))
    implementation = stable_hash({
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("aegis_arena.py", "aegis_compression_lab.py", "aegis_compression_atlas.py")
    })
    host = stable_hash((platform.platform(), platform.machine(), platform.python_version(),
                        platform.processor(), time.get_clock_info("perf_counter").resolution))
    material = (implementation, host, tuple(summaries), tuple(pairs),
                all(v.all_equal for v in summaries))
    return Atlas(*material, stable_hash(("compression-atlas-v1", material)))
