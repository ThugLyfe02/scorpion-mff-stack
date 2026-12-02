"""Measured Singularity experiment: shared daily feature calculation.

Runs real arena decision code and a reduced equivalent implementation on
synthetic workloads. No candidate imports, subprocesses, credentials or orders.
"""
from __future__ import annotations

import hashlib
import platform
import statistics
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .aegis_arena import Arm, TapeRow, _position
from .aegis_singularity import _p99
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Workload:
    arms: tuple[Arm, ...]
    rows: tuple[TapeRow | None, ...]


def reference(work: Workload) -> tuple[tuple[float | None, ...], ...]:
    panels = []
    for arm in work.arms:
        history: list[float] = []
        values: list[float | None] = []
        for row in work.rows:
            if row is None:
                history.clear()
                values.append(None)
            else:
                history.append(row.prior_return)
                values.append(_position(arm, row, history))
        panels.append(tuple(values))
    return tuple(panels)


def shared_features(work: Workload) -> tuple[tuple[float | None, ...], ...]:
    """Compute each causal rolling mean once per day, not once per arm.

    Uses the same fmean and history reset semantics; no approximation,
    lookahead, retained global cache or changed execution policy.
    """
    lookbacks = sorted({a.lookback for a in work.arms
                        if a.kind in {"MOMENTUM", "REVERSION"}})
    history: list[float] = []
    panels: list[list[float | None]] = [[] for _ in work.arms]
    for row in work.rows:
        if row is None:
            history.clear()
            for panel in panels:
                panel.append(None)
            continue
        history.append(row.prior_return)
        means = {n: statistics.fmean(history[-n:]) for n in lookbacks if len(history) >= n}
        for arm, panel in zip(work.arms, panels, strict=True):
            if arm.kind not in {"MOMENTUM", "REVERSION"}:
                panel.append(_position(arm, row, history))
                continue
            mean = means.get(arm.lookback)
            if mean is None:
                panel.append(0.0)
            elif arm.kind == "MOMENTUM":
                panel.append(float(mean > arm.threshold))
            else:
                panel.append(float(mean < -arm.threshold))
    return tuple(tuple(panel) for panel in panels)


def fixture(index: int) -> Workload:
    arms = tuple(Arm(f"arm-{i}", "MOMENTUM" if i % 2 else "REVERSION",
                     1+i%12, i, (i%7)*0.001, None) for i in range(96))
    arms += tuple(Arm(k, k, 1, 7, 0, None) for k in ("CASH", "HOLD", "REFERENCE", "RANDOM"))
    rows: list[TapeRow | None] = []
    for i in range(48):
        day = date(2026, 1, 1)+timedelta(days=i)
        if (i+index)%19 == 0:
            rows.append(None)
        else:
            r = ((i*17+index*13)%41-20)/1000
            rows.append(TapeRow(day, r, -r, r/2, 5, (i%3)/2, "UP"))
    return Workload(arms, tuple(rows))


@dataclass(frozen=True, slots=True)
class BenchmarkPair:
    workload_sha256: str
    output_sha256: str
    equal: bool
    reference_first: bool
    reference_wall_ns: int
    candidate_wall_ns: int
    reference_cpu_ns: int
    candidate_cpu_ns: int


@dataclass(frozen=True, slots=True)
class CompressionLab:
    implementation_sha256: str
    host_sha256: str
    pairs: tuple[BenchmarkPair, ...]
    reference_p99_ns: int | None
    candidate_p99_ns: int | None
    cpu_saving_fraction: float
    all_equal: bool
    report_sha256: str
    authority: str = "SYNTHETIC_OFFLINE_BENCHMARK_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    certifies_economic_value: bool = False


def _measure(work: Workload, *, candidate: bool) -> tuple[
    tuple[tuple[float | None, ...], ...], int, int,
]:
    cpu = time.process_time_ns()
    wall = time.perf_counter_ns()
    output = shared_features(work) if candidate else reference(work)
    return output, time.perf_counter_ns()-wall, time.process_time_ns()-cpu


def run_compression_lab(samples: int = 100) -> CompressionLab:
    if type(samples) is not int or not 100 <= samples <= 512:
        raise ValueError("compression benchmark sample bound")
    for i in range(4):
        work = fixture(i)
        reference(work)
        shared_features(work)
    pairs = []
    for i in range(samples):
        work = fixture(i+4)
        if i%2 == 0:
            a, aw, ac = _measure(work, candidate=False)
            b, bw, bc = _measure(work, candidate=True)
        else:
            b, bw, bc = _measure(work, candidate=True)
            a, aw, ac = _measure(work, candidate=False)
        pairs.append(BenchmarkPair(stable_hash(work), stable_hash((a, b)), a == b,
                                   i%2 == 0, aw, bw, ac, bc))
    code = stable_hash({
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("aegis_arena.py", "aegis_compression_lab.py")
    })
    host = stable_hash((platform.platform(), platform.machine(), platform.python_version(),
                        platform.processor(), time.get_clock_info("perf_counter").resolution))
    rows = tuple(pairs)
    cpu = 1-sum(p.candidate_cpu_ns for p in rows)/max(1, sum(p.reference_cpu_ns for p in rows))
    material = (code, host, rows, _p99([p.reference_wall_ns for p in rows]),
                _p99([p.candidate_wall_ns for p in rows]), cpu, all(p.equal for p in rows))
    return CompressionLab(*material, stable_hash(("compression-lab-v1", material)))
