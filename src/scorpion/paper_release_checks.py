"""Pure, fail-closed paper release evidence checks. No network or order authority."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

MAX_BYTES = 32 * 1024 * 1024
CI_STEPS = (
    "ruff check src tests",
    "mypy src/scorpion",
    "pytest",
    "Rehearse paper failure invariants offline",
    "Measure matched deterministic processing under Arena pressure",
    "Measure strict paper capture on CI filesystem (synthetic)",
)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_pinned(path: Path, pin: str, limit: int = MAX_BYTES) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ValueError("invalid SHA256 pin")
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if not raw or len(raw) > limit or sha256(raw) != pin:
        raise ValueError("missing, oversized or mismatched artifact")
    return raw


def object_json(raw: bytes) -> dict[str, Any]:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid(value: str) -> Any:
        raise ValueError("nonfinite JSON: " + value)

    parsed = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)
    if not isinstance(parsed, dict):
        raise ValueError("expected JSON object")
    return parsed


def exact_revision(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("invalid release revision")
    return value


def numeric(value: object, *, minimum: int = 0, maximum: int = 10**15) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid integer evidence")
    return value


def ci_blockers(run: dict[str, Any], jobs: dict[str, Any], revision: str) -> tuple[str, ...]:
    """Validate retained GitHub REST responses; does not authenticate their origin."""
    exact_revision(revision)
    blockers: set[str] = set()
    if (
        run.get("head_sha") != revision or run.get("name") != "ci"
        or run.get("status") != "completed" or run.get("conclusion") != "success"
    ):
        blockers.add("ci_exact_head_not_successful")
    run_id = numeric(run.get("id"), minimum=1)
    attempt = numeric(run.get("run_attempt"), minimum=1)
    rows = jobs.get("jobs")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("CI jobs roster")
    if numeric(jobs.get("total_count"), minimum=1) != len(rows):
        blockers.add("ci_jobs_incomplete")
    ids: set[int] = set()
    test_jobs = 0
    for job in rows:
        if not isinstance(job, dict):
            raise ValueError("CI job schema")
        identity = numeric(job.get("id"), minimum=1)
        if identity in ids:
            blockers.add("ci_duplicate_job")
        ids.add(identity)
        if (
            job.get("run_id") != run_id or job.get("run_attempt") != attempt
            or job.get("head_sha") != revision or job.get("status") != "completed"
            or job.get("conclusion") != "success"
        ):
            blockers.add("ci_job_scope_or_failure")
        if job.get("name") not in ("test (3.13)", "test"):
            continue
        test_jobs += 1
        steps = job.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
            raise ValueError("CI steps roster")
        for required in CI_STEPS:
            matches = [s for s in steps if isinstance(s, dict)
                       and s.get("name") in (required, "Run " + required)]
            if len(matches) != 1 or matches[0].get("conclusion") != "success":
                blockers.add("ci_required_step_missing_or_failed:" + required)
    if test_jobs != 1:
        blockers.add("ci_required_test_job_missing_or_duplicate")
    return tuple(sorted(blockers))


def p99(values: list[int]) -> int:
    if len(values) < 100:
        raise ValueError("insufficient p99 samples")
    ordered = sorted(values)
    return ordered[(99 * len(ordered) + 99) // 100 - 1]


def contention_blockers(report: dict[str, Any]) -> tuple[str, ...]:
    """Recompute matched tails from raw ABBA samples, not claimed summary scores."""
    phases = report.get("phases")
    if not isinstance(phases, list) or len(phases) != 4:
        raise ValueError("matched benchmark roster")
    modes = ("BASELINE", "ARENA_LOAD", "ARENA_LOAD", "BASELINE")
    values: dict[tuple[str, str], list[int]] = {}
    lengths: dict[str, int] = {}
    states: set[str] = set()
    blockers: set[str] = set()
    if report.get("authority") != "SYNTHETIC_LOCAL_CONTENTION_ONLY":
        blockers.add("benchmark_scope")
    if report.get("authorizes_orders") is not False:
        blockers.add("benchmark_authority")
    for mode, phase in zip(modes, phases, strict=True):
        if not isinstance(phase, dict) or phase.get("mode") != mode:
            raise ValueError("matched benchmark phase order")
        state = phase.get("state_sha256")
        if not isinstance(state, str) or not re.fullmatch(r"[0-9a-f]{64}", state):
            raise ValueError("benchmark state digest")
        states.add(state)
        if phase.get("receipt_order_verified") is not True:
            blockers.add("benchmark_receipt_integrity")
        batches = numeric(phase.get("research_batches"))
        cpu = numeric(phase.get("research_cpu_ns"))
        if (mode == "ARENA_LOAD" and (batches < 2 or cpu == 0)) or (
            mode == "BASELINE" and (batches or cpu)
        ):
            blockers.add("benchmark_load_not_demonstrated")
        for field, minimum, maximum in (
            ("core_us", 1000, 10000), ("durable_us", 100, 512), ("receipt_us", 100, 512),
        ):
            raw = phase.get(field)
            if not isinstance(raw, list) or not minimum <= len(raw) <= maximum:
                raise ValueError("benchmark sample count: " + field)
            if field in lengths and lengths[field] != len(raw):
                blockers.add("benchmark_unmatched_sample_counts")
            lengths[field] = len(raw)
            values.setdefault((mode, field), []).extend(
                numeric(v, maximum=10**9) for v in raw
            )
    if lengths["durable_us"] != lengths["receipt_us"]:
        blockers.add("benchmark_durable_receipt_coverage")
    if len(states) != 1:
        blockers.add("benchmark_behavior_divergence")
    for field, limit in (("core_us", 15_000), ("durable_us", 150_000)):
        base = p99(values[("BASELINE", field)])
        loaded = p99(values[("ARENA_LOAD", field)])
        if max(base, loaded) > limit:
            blockers.add("benchmark_absolute_p99:" + field)
        if 10 * loaded > 11 * max(1, base):
            blockers.add("benchmark_interference_p99:" + field)
    return tuple(sorted(blockers))

def historical_blockers(report: dict[str, Any]) -> tuple[str, ...]:
    """Refuse incomplete archive inventories; do not establish usage rights."""
    if (
        report.get("schema") != "scorpion.historical-handoff-review.v1"
        or report.get("status") != "DEVELOPMENT_INVENTORY_REVIEW_REQUIRED"
        or report.get("usage") != "HISTORICAL_DEVELOPMENT_ONLY"
        or report.get("holdout_eligible") is not False
        or report.get("authorizes_orders") is not False
        or report.get("blockers") != []
        or report.get("missing_names") != [] or report.get("unexpected_names") != []
    ):
        return ("historical_handoff_incomplete_or_wrong_scope",)
    expected = numeric(report.get("expected_archives"), minimum=1, maximum=32)
    present = numeric(report.get("present_archives"), maximum=32)
    corpus = report.get("corpus")
    if not isinstance(corpus, dict):
        return ("historical_corpus_missing",)
    archive_pins = corpus.get("archive_pins")
    audit_pins = corpus.get("audit_pins")
    if (
        present != expected
        or not isinstance(archive_pins, list) or not isinstance(audit_pins, list)
        or len(archive_pins) != expected or len(audit_pins) != expected
        or any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)
               for v in archive_pins + audit_pins)
        or len(set(archive_pins)) != expected or len(set(audit_pins)) != expected
        or corpus.get("usage") != "HISTORICAL_DEVELOPMENT_ONLY"
        or corpus.get("holdout_eligible") is not False
        or corpus.get("authorizes_orders") is not False
    ):
        return ("historical_corpus_roster_or_scope",)
    total = numeric(corpus.get("call_rows"))
    unique = numeric(corpus.get("unique_exact_call_records"))
    repeated = numeric(corpus.get("repeated_exact_call_records"))
    if unique + repeated != total:
        return ("historical_corpus_count_mismatch",)
    return ()
