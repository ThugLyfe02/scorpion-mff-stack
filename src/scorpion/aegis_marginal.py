"""Rebuild dispatch evidence and multidimensional marginal resource attribution.

Measured resource differences are descriptive and workload-specific. No
prediction or economic advantage is inferred from identical decisions.
"""
from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass
from pathlib import Path

from .aegis_arena import _pin
from .aegis_compression_atlas import STRATA, workload
from .aegis_dispatch_lab import MODES, Observation, Summary, dispatch
from .aegis_science import _digest
from .aegis_singularity import _p99
from .execution_meta_labels import _fields, _text
from .provenance import canonical_json, stable_hash


@dataclass(frozen=True, slots=True)
class MarginalResource:
    stratum: str
    mode: str
    exact_decision_agreement: bool
    cpu_saved_ns: int
    cpu_saving_fraction: float
    p99_saved_ns: int
    extra_peak_python_bytes: int
    dominated: bool
    review_state: str


@dataclass(frozen=True, slots=True)
class MarginalReport:
    source_sha256: str
    implementation_sha256: str
    host_sha256: str
    observations: int
    resources: tuple[MarginalResource, ...]
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    verifies_measurement_authenticity: bool = False
    certifies_economic_value: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def review_marginal(path: Path, pin: str) -> MarginalReport:
    data = _pin(path, pin, 8 << 20)
    _fields(data, {"implementation_sha256", "host_sha256", "observations", "summaries",
                   "all_equal", "report_sha256", "authority", "authorizes_orders",
                   "authorizes_promotion"})
    if data["authority"] != "SYNTHETIC_RESEARCH_ONLY" or any(
        data[k] is not False for k in ("authorizes_orders", "authorizes_promotion")
    ):
        raise ValueError("marginal authority")
    implementation = _text(data["implementation_sha256"])
    host = _text(data["host_sha256"])
    _digest(implementation)
    _digest(host)
    expected_impl = stable_hash({
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("aegis_arena.py", "aegis_compression_lab.py",
                     "aegis_compression_atlas.py", "aegis_dispatch_lab.py")
    })
    if implementation != expected_impl:
        raise ValueError("marginal implementation mismatch")
    raw = data["observations"]
    if not isinstance(raw, list) or len(raw)%15 or not 1500 <= len(raw) <= 3840:
        raise ValueError("marginal observation roster")
    samples = len(raw)//15
    orders = tuple(itertools.permutations(MODES))
    observations: list[Observation] = []
    summaries: list[Summary] = []
    results: list[MarginalResource] = []
    offset = 0
    for stratum in STRATA:
        grouped: dict[str, list[Observation]] = {m: [] for m in MODES}
        for i in range(samples):
            work = workload(i+1001, stratum)
            case = stable_hash(work)
            for order, mode in enumerate(orders[i%len(orders)]):
                row = raw[offset]
                offset += 1
                _fields(row, {"stratum", "case_sha256", "mode", "order", "output_sha256",
                              "cpu_ns", "wall_ns", "peak_python_bytes"})
                if (
                    row["stratum"] != stratum or row["case_sha256"] != case
                    or row["mode"] != mode or type(row["order"]) is not int
                    or row["order"] != order
                ):
                    raise ValueError("marginal matched roster mismatch")
                digest = stable_hash(dispatch(work, mode))
                if row["output_sha256"] != digest:
                    raise ValueError("marginal output mismatch")
                values: list[int] = []
                for key in ("cpu_ns", "wall_ns", "peak_python_bytes"):
                    v = row[key]
                    if type(v) is not int or not 1 <= v <= 60_000_000_000:
                        raise ValueError("marginal measurement bound")
                    values.append(v)
                observation = Observation(stratum, case, mode, order, digest,
                                   values[0], values[1], values[2])
                observations.append(observation)
                grouped[mode].append(observation)
        baseline = grouped["REFERENCE"]
        local: list[Summary] = []
        for mode in MODES:
            rows = grouped[mode]
            summary = Summary(
                stratum, mode, samples, sum(v.cpu_ns for v in rows),
                _p99([v.wall_ns for v in rows]), max(v.peak_python_bytes for v in rows),
                all(a.output_sha256 == b.output_sha256
                    for a, b in zip(baseline, rows, strict=True)),
            )
            local.append(summary)
            summaries.append(summary)
        ref = local[0]
        assert ref.wall_p99_ns is not None
        for item in local:
            assert item.wall_p99_ns is not None
            dominated = False
            for other in local:
                if other.mode == item.mode or not other.all_equal:
                    continue
                assert other.wall_p99_ns is not None
                lhs = (other.cpu_ns, other.wall_p99_ns, other.peak_python_bytes)
                rhs = (item.cpu_ns, item.wall_p99_ns, item.peak_python_bytes)
                if all(a <= b for a, b in zip(lhs, rhs, strict=True)) and lhs != rhs:
                    dominated = True
            state = "REVIEW_REQUIRED"
            if not item.all_equal:
                state = "BEHAVIOR_REGRESSION"
            elif dominated:
                state = "RESOURCE_DOMINATED"
            elif item.peak_python_bytes > ref.peak_python_bytes:
                state = "MEMORY_TRADEOFF"
            results.append(MarginalResource(
                stratum, item.mode, item.all_equal, ref.cpu_ns-item.cpu_ns,
                1-item.cpu_ns/ref.cpu_ns, ref.wall_p99_ns-item.wall_p99_ns,
                item.peak_python_bytes-ref.peak_python_bytes, dominated, state,
            ))
    equal = all(v.all_equal for v in summaries)
    original = (implementation, host, tuple(observations), tuple(summaries), equal)
    if (
        data["report_sha256"] != stable_hash(("dispatch-lab-v1", original))
        or data["all_equal"] is not equal
        or canonical_json(data["summaries"]) != canonical_json(tuple(summaries))
    ):
        raise ValueError("marginal summary mismatch")
    material = (pin, implementation, host, len(observations), tuple(results))
    return MarginalReport(*material, stable_hash(("marginal-resource-v1", material)))
