"""Matched local contention benchmark, never broker execution.

Runs actual deterministic parsing/reduction and durable rejected-channel ingress
against a separate bounded Arena process. No production credentials or orders.
"""
from __future__ import annotations

import asyncio
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .aegis_arena import TapeRow
from .aegis_screen import grid_arms, screen
from .hot_path_benchmark import _core_corpus, _full_path_corpus, _run_full_path, _sqlite_modes
from .pipeline import Pipeline
from .processing_order import inspect_processing_order
from .profiling import profile_messages
from .provenance import stable_hash
from .store import Store


@dataclass(frozen=True, slots=True)
class Tail:
    samples: int
    p50_us: int
    p95_us: int
    p99_us: int
    p999_us: int | None
    maximum_us: int


def tails(values: tuple[int, ...]) -> Tail:
    if not values or any(type(v) is not int or v < 0 for v in values):
        raise ValueError("invalid latency samples")
    ordered = sorted(values)
    n = len(ordered)

    def q(p: float) -> int:
        return ordered[math.ceil(p*n)-1]

    return Tail(n, q(.5), q(.95), q(.99), q(.999) if n >= 10000 else None, ordered[-1])


def pressure(directory: Path, candidates: int) -> None:
    """Child process only; bounded runtime and no arbitrary user code."""
    arms = grid_arms(candidates)
    tape = tuple(TapeRow(date(2025, 1, 1)+timedelta(days=i), (i%17-8)/1000,
                         (i%13-6)/1000, 0, 2+i%5, .5,
                         ("UP", "DOWN", "SIDEWAYS", "VOLATILE", "LIQUIDITY_STRESS")[i%5])
                 for i in range(100))
    start = time.monotonic_ns()
    cpu = time.process_time_ns()
    count = 0
    while not (directory / "stop").exists() and time.monotonic_ns()-start < 90_000_000_000:
        result = screen(arms, tape)
        if result.authorizes_orders or len(result.candidates) != candidates:
            raise RuntimeError("invalid research result")
        count += 1
        if count == 1:
            (directory / "ready").touch()
    (directory / "done").write_text(f"{count},{time.process_time_ns()-cpu}", encoding="ascii")


@dataclass(frozen=True, slots=True)
class Phase:
    mode: str
    core_us: tuple[int, ...]
    receipt_us: tuple[int, ...]
    durable_us: tuple[int, ...]
    state_sha256: str
    receipt_order_verified: bool
    research_batches: int
    research_cpu_ns: int


def _phase(root: Path, mode: str, core_count: int, durable_count: int) -> Phase:
    stamp = datetime(2026, 11, 23, 15, tzinfo=UTC)
    profile = profile_messages(_core_corpus(core_count, stamp),
                               allowed_author_ids=frozenset({"benchmark-author"}))
    db = root / "benchmark.db"
    store = Store(db)
    pipe = Pipeline(store, allowed_author_ids=frozenset({"benchmark-author"}))
    receipt, durable = asyncio.run(
        _run_full_path(store, pipe, _full_path_corpus(durable_count, stamp)),
    )
    order = inspect_processing_order(db)
    journal, sync = _sqlite_modes(db)
    valid = (order.complete and order.raw_count == order.receipt_ordered_count
             == order.signal_count == order.process_ordered_count == durable_count
             and journal.lower() == "wal" and sync >= 2)
    return Phase(mode, tuple(v.total_us for v in profile.samples), tuple(receipt),
                 tuple(durable), profile.final_state_fingerprint, valid, 0, 0)


def _loaded(root: Path, core_count: int, durable_count: int, candidates: int) -> Phase:
    from dataclasses import replace

    # Do not forward brokerage keys or arbitrary environment configuration.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "PYTHONPATH") if k in os.environ}
    cmd = [sys.executable, "-c",
           "from pathlib import Path; from scorpion.aegis_hyperion import pressure; "
           "import sys; pressure(Path(sys.argv[1]), int(sys.argv[2]))", str(root), str(candidates)]
    with subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL) as child:
        try:
            deadline = time.monotonic()+30
            while not (root / "ready").exists():
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("research pressure did not start")
                time.sleep(.02)
            result = _phase(root, "ARENA_LOAD", core_count, durable_count)
            if child.poll() is not None:
                raise RuntimeError("research pressure ended before measurement")
            (root / "stop").touch()
            if child.wait(timeout=30) != 0:
                raise RuntimeError("research pressure failed")
            count, cpu = map(int, (root / "done").read_text(encoding="ascii").split(","))
            if count < 2 or cpu <= 0:
                raise RuntimeError("insufficient research pressure evidence")
            return replace(result, research_batches=count, research_cpu_ns=cpu)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


@dataclass(frozen=True, slots=True)
class HyperionReport:
    phases: tuple[Phase, ...]
    baseline_core: Tail
    loaded_core: Tail
    baseline_durable: Tail
    loaded_durable: Tail
    baseline_receipt: Tail
    loaded_receipt: Tail
    behavioral_agreement: bool
    blockers: tuple[str, ...]
    host_sha256: str
    report_sha256: str
    authority: str = "SYNTHETIC_LOCAL_CONTENTION_ONLY"
    certifies_production_isolation: bool = False
    authorizes_orders: bool = False


def run_hyperion(core_count: int = 5000, durable_count: int = 128,
                 candidates: int = 2000) -> HyperionReport:
    if not 1000 <= core_count <= 10000 or not 32 <= durable_count <= 512:
        raise ValueError("hyperion sample bounds")
    if not 128 <= candidates <= 12000:
        raise ValueError("hyperion pressure bounds")
    phases = []
    with tempfile.TemporaryDirectory(prefix="hyperion-") as folder:
        for i, mode in enumerate(("BASELINE", "ARENA_LOAD", "ARENA_LOAD", "BASELINE")):
            root = Path(folder) / str(i)
            root.mkdir()
            phases.append(_loaded(root, core_count, durable_count, candidates)
                          if mode == "ARENA_LOAD" else _phase(root, mode, core_count, durable_count))

    def aggregate(mode: str, field: str) -> Tail:
        values: list[int] = []
        for phase in phases:
            if phase.mode == mode:
                values.extend(getattr(phase, field))
        return tails(tuple(values))

    bc, lc = (aggregate(m, "core_us") for m in ("BASELINE", "ARENA_LOAD"))
    bd, ld = (aggregate(m, "durable_us") for m in ("BASELINE", "ARENA_LOAD"))
    br, lr = (aggregate(m, "receipt_us") for m in ("BASELINE", "ARENA_LOAD"))
    equal = len({p.state_sha256 for p in phases}) == 1 and all(
        p.receipt_order_verified for p in phases
    )
    blockers = ["PRODUCTION_RESOURCE_ISOLATION_UNVERIFIED", "BROKER_PATH_NOT_MEASURED"]
    if not equal:
        blockers.append("BEHAVIOR_OR_DURABILITY_REGRESSION")
    if lc.p99_us > 15000 or ld.p99_us > 150000:
        blockers.append("EXISTING_ABSOLUTE_LATENCY_BUDGET_EXCEEDED")
    if lc.p99_us > 2*max(1, bc.p99_us) or ld.p99_us > 2*max(1, bd.p99_us):
        blockers.append("CONTENTION_P99_REVIEW_REQUIRED")
    if ld.p999_us is None:
        blockers.append("DURABLE_P999_UNMEASURED")
    host = stable_hash((platform.platform(), platform.machine(), platform.python_version(),
                        os.cpu_count()))
    material = (tuple(phases), bc, lc, bd, ld, br, lr, equal, tuple(blockers), host)
    return HyperionReport(*material, stable_hash(("hyperion-v1", material)))
