"""Measure adaptive dispatch including selector cost; memory measured separately.

Fixed synthetic workloads, no credentials, no arbitrary candidate execution.
"""
from __future__ import annotations

import hashlib
import itertools
import platform
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path

from .aegis_arena import prefer_shared_features
from .aegis_compression_atlas import STRATA, workload
from .aegis_compression_lab import Workload, reference, shared_features
from .aegis_singularity import _p99
from .provenance import stable_hash

MODES = ("REFERENCE", "SHARED", "ADAPTIVE")


def dispatch(work: Workload, mode: str) -> tuple[tuple[float | None, ...], ...]:
    if mode not in MODES:
        raise ValueError("unknown dispatch mode")
    shared = mode == "SHARED" or (
        mode == "ADAPTIVE" and prefer_shared_features(work.arms, len(work.rows))
    )
    return shared_features(work) if shared else reference(work)


@dataclass(frozen=True, slots=True)
class Observation:
    stratum: str
    case_sha256: str
    mode: str
    order: int
    output_sha256: str
    cpu_ns: int
    wall_ns: int
    peak_python_bytes: int


@dataclass(frozen=True, slots=True)
class Summary:
    stratum: str
    mode: str
    cases: int
    cpu_ns: int
    wall_p99_ns: int | None
    peak_python_bytes: int
    all_equal: bool


@dataclass(frozen=True, slots=True)
class DispatchReport:
    implementation_sha256: str
    host_sha256: str
    observations: tuple[Observation, ...]
    summaries: tuple[Summary, ...]
    all_equal: bool
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def run_dispatch_lab(samples: int = 100) -> DispatchReport:
    if type(samples) is not int or not 100 <= samples <= 256:
        raise ValueError("dispatch sample bound")
    if tracemalloc.is_tracing():
        raise ValueError("dispatch requires exclusive Python allocation tracing")
    observations = []
    summaries = []
    orders = tuple(itertools.permutations(MODES))
    for name in STRATA:
        for mode in MODES:
            dispatch(workload(1000, name), mode)
        rows: list[Observation] = []
        for i in range(samples):
            # Different fixture indices, but not an independently blind dataset.
            work = workload(i+1001, name)
            case = stable_hash(work)
            for order, mode in enumerate(orders[i%len(orders)]):
                cpu, wall = time.process_time_ns(), time.perf_counter_ns()
                output = dispatch(work, mode)
                elapsed, consumed = time.perf_counter_ns()-wall, time.process_time_ns()-cpu
                digest = stable_hash(output)
                del output
                # Allocation tracing distorts timings, so run a separate pass.
                tracemalloc.start()
                try:
                    replay = dispatch(work, mode)
                    _, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
                if stable_hash(replay) != digest:
                    raise ValueError("dispatch repeatability mismatch")
                del replay
                rows.append(Observation(name, case, mode, order, digest, consumed, elapsed, peak))
        baseline = {v.case_sha256: v.output_sha256 for v in rows if v.mode == "REFERENCE"}
        for mode in MODES:
            selected = [v for v in rows if v.mode == mode]
            summaries.append(Summary(
                name, mode, len(selected), sum(v.cpu_ns for v in selected),
                _p99([v.wall_ns for v in selected]), max(v.peak_python_bytes for v in selected),
                all(v.output_sha256 == baseline[v.case_sha256] for v in selected),
            ))
        observations.extend(rows)
    implementation = stable_hash({
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("aegis_arena.py", "aegis_compression_lab.py",
                     "aegis_compression_atlas.py", "aegis_dispatch_lab.py")
    })
    host = stable_hash((platform.platform(), platform.machine(), platform.python_version(),
                        platform.processor(), time.get_clock_info("perf_counter").resolution))
    material = (implementation, host, tuple(observations), tuple(summaries),
                all(v.all_equal for v in summaries))
    return DispatchReport(*material, stable_hash(("dispatch-lab-v1", material)))
