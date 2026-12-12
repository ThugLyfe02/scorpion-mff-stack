"""Singularity: paired predictive noninferiority and resource evidence review.

Declared ablation identities and measurements do not certify execution of
either binary. Only independently captured, matched evidence may support review.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _number, _pin
from .aegis_court import load_court
from .aegis_science import _digest
from .execution_meta_labels import _fields, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ResourcePair:
    case: str
    incumbent_ns: int
    candidate_ns: int
    incumbent_cpu_ns: int
    candidate_cpu_ns: int


@dataclass(frozen=True, slots=True)
class SingularityReport:
    court_sha256: str
    policy_sha256: str
    measurements_sha256: str
    candidate: str
    removed_components: tuple[str, ...]
    matched_cases: int
    predictive_lower: float
    predictive_upper: float
    incumbent_p99_ns: int | None
    candidate_p99_ns: int | None
    cpu_saving_fraction: float | None
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    verifies_measurement_authenticity: bool = False
    verifies_component_removal: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _p99(values: list[int]) -> int | None:
    return sorted(values)[math.ceil(0.99*len(values))-1] if values else None


def review_singularity(
    *, policy: Path, policy_pin: str, court: Path, court_pin: str,
    measurements: Path, measurements_pin: str, as_of: datetime,
) -> SingularityReport:
    cfg = _pin(policy, policy_pin, 32768)
    _fields(cfg, {"schema", "authority", "candidate", "reference", "court_roster_sha256",
                  "candidate_revision", "reference_revision", "removed_components",
                  "noninferiority_margin", "minimum_cases", "maximum_p99_ns",
                  "minimum_cpu_saving_fraction", "host_sha256", "workload_sha256"})
    if cfg["schema"] != "scorpion.singularity.v1" or cfg["authority"] != "RESEARCH_ONLY":
        raise ValueError("singularity policy scope")
    candidate, reference = _text(cfg["candidate"]), _text(cfg["reference"])
    for field in ("candidate_revision", "reference_revision", "host_sha256",
                  "workload_sha256", "court_roster_sha256"):
        _digest(_text(cfg[field]))
    if candidate == reference or cfg["candidate_revision"] == cfg["reference_revision"]:
        raise ValueError("singularity distinct revisions required")
    removed = cfg["removed_components"]
    if not isinstance(removed, list) or not 1 <= len(removed) <= 64:
        raise ValueError("singularity removal roster")
    components = tuple(sorted(_text(v) for v in removed))
    if len(set(components)) != len(components) or any(not v or len(v) > 128 for v in components):
        raise ValueError("singularity component identity")
    minimum, ceiling = cfg["minimum_cases"], cfg["maximum_p99_ns"]
    if type(minimum) is not int or not 100 <= minimum <= 4096:
        raise ValueError("singularity sample floor")
    if type(ceiling) is not int or not 1 <= ceiling <= 60_000_000_000:
        raise ValueError("singularity latency ceiling")
    margin = _number(cfg["noninferiority_margin"], 0, 0.1)
    saving = _number(cfg["minimum_cpu_saving_fraction"], 0, 1)
    result = load_court(court, court_pin, as_of=as_of)
    raw_court = _pin(court, court_pin, 16 << 20)
    if result.roster_sha256 != cfg["court_roster_sha256"] or raw_court["reference"] != reference:
        raise ValueError("singularity reference roster mismatch")
    score = next((v for v in result.scores if v.agent == candidate), None)
    ref_score = next((v for v in result.scores if v.agent == reference), None)
    if score is None or ref_score is None:
        raise ValueError("singularity arm missing")
    data = _pin(measurements, measurements_pin, 4 << 20)
    _fields(data, {"schema", "authority", "policy_sha256", "court_sha256",
                   "host_sha256", "workload_sha256", "candidate_revision",
                   "reference_revision", "pairs"})
    if data["schema"] != "scorpion.singularity-measurements.v1" or (
        data["authority"] != "RESEARCH_ONLY" or data["policy_sha256"] != policy_pin
        or data["court_sha256"] != court_pin
        or any(data[k] != cfg[k] for k in ("host_sha256", "workload_sha256",
                                          "candidate_revision", "reference_revision"))
    ):
        raise ValueError("singularity measurement scope")
    if not isinstance(data["pairs"], list) or len(data["pairs"]) > 4096:
        raise ValueError("singularity measurement bound")
    expected = {_text(v["identity"]) for v in raw_court["cases"]}
    pairs: dict[str, ResourcePair] = {}
    for row in data["pairs"]:
        _fields(row, {"case", "incumbent_ns", "candidate_ns",
                      "incumbent_cpu_ns", "candidate_cpu_ns"})
        case = _text(row["case"])
        if case not in expected or case in pairs:
            raise ValueError("singularity measurement roster")
        values = []
        for field in ("incumbent_ns", "candidate_ns", "incumbent_cpu_ns", "candidate_cpu_ns"):
            v = row[field]
            if type(v) is not int or not 1 <= v <= 60_000_000_000:
                raise ValueError("singularity measurement value")
            values.append(v)
        pairs[case] = ResourcePair(case, *values)
    blockers = {"INDEPENDENT_MEASUREMENT_CUSTODY_REQUIRED", "ACTUAL_ABLATION_UNVERIFIED",
                "ECONOMIC_AND_SAFETY_QUALIFICATION_REQUIRED"}
    complete = (
        score.status != "INCOMPLETE" and ref_score.status != "INCOMPLETE"
        and score.scored_cases == ref_score.scored_cases == len(expected)
        and len(expected) >= minimum and set(pairs) == expected
    )
    p99_a = p99_b = None
    fraction = None
    if not complete:
        blockers.add("COMPLETE_MATCHED_ROSTER_REQUIRED")
    else:
        p99_a = _p99([v.incumbent_ns for v in pairs.values()])
        p99_b = _p99([v.candidate_ns for v in pairs.values()])
        fraction = 1-statistics.fmean(v.candidate_cpu_ns for v in pairs.values())/(
            statistics.fmean(v.incumbent_cpu_ns for v in pairs.values())
        )
        if not result.sequential_chronology_supported:
            blockers.add("OVERLAPPING_OR_UNRESOLVED_CASES")
        if score.paired_gain_lower <= -margin:
            blockers.add("NONINFERIORITY_UNESTABLISHED")
        if p99_a is None or p99_b is None or p99_b > min(p99_a, ceiling):
            blockers.add("LATENCY_REGRESSION")
        if fraction < saving:
            blockers.add("CPU_SAVING_UNESTABLISHED")
    material = (result.report_sha256, policy_pin, measurements_pin, candidate, components,
                len(pairs), score.paired_gain_lower, score.paired_gain_upper,
                p99_a, p99_b, fraction, tuple(sorted(blockers)), "WITHHELD")
    return SingularityReport(*material, stable_hash(("singularity-v1", material)))
