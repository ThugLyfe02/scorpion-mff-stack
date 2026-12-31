"""Same-host paired revision benchmark of the fixed synthetic lifecycle matrix."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

BASELINE = "b6024e392ff059deae08142b39132aa15144ad5b"
PAIRS = 8
LIMIT_NS = 5_000_000_000
MAX_REPORT_BYTES = 512 * 1024
# Canonical complete matrix output at the pinned baseline, not just its summary.
EXPECTED_MATRIX_SHA256 = "53c6c13248c37a07b79a5e7df44604593a17619e9d761c0dec8dcd528a2b4e1f"
_CHILD = """
import json, sys
from pathlib import Path
source = Path(sys.argv[1]).resolve(strict=True)
sys.path.insert(0, str(source))
import scorpion
from scorpion import hive_replay_matrix
if (Path(scorpion.__file__).resolve() != source / "scorpion" / "__init__.py"
        or Path(hive_replay_matrix.__file__).resolve()
        != source / "scorpion" / "hive_replay_matrix.py"):
    raise RuntimeError("benchmark imported outside pinned source")
print(json.dumps(hive_replay_matrix.run_matrix(64, 16), sort_keys=True,
                 separators=(",", ":"), allow_nan=False))
"""


def pin(value: str) -> str:
    if len(value) != 40 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("expected commit SHA")
    return value


def check_checkout(root: Path, revision: str) -> Path:
    """Reject wrong or tracked-dirty checkouts; source authenticity is supplied by CI."""
    pin(revision)
    root = root.resolve(strict=True)
    for args, expected in (
        (["rev-parse", "HEAD"], revision),
        (["status", "--porcelain", "--untracked-files=no"], ""),
    ):
        result = subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True,
            text=True, timeout=5,
        )
        if result.stdout.strip() != expected:
            raise ValueError("revision or tracked working tree differs")
    source = root / "src"
    if not (source / "scorpion" / "hive_replay_matrix.py").is_file():
        raise ValueError("matrix source missing")
    return source


def sample(source: Path) -> int:
    """Measure external process wall time, including imports and serialization."""
    source = source.resolve(strict=True)
    package = source / "scorpion"
    # A namespace directory can lose to an installed regular package even
    # when sys.path lists the intended source first. Reject that fallback.
    if any(not (package / name).is_file() or (package / name).is_symlink()
           for name in ("__init__.py", "hive_replay_matrix.py")) or package.is_symlink():
        raise ValueError("matrix source package missing or aliased")
    with TemporaryDirectory() as directory:
        path = Path(directory) / "matrix.json"
        with path.open("wb") as out:
            start = time.perf_counter_ns()
            subprocess.run(
                [sys.executable, "-I", "-B", "-X", f"pycache_prefix={directory}/cache",
                 "-c", _CHILD, str(source)],
                cwd=directory, env={"PATH": os.defpath, "LANG": "C.UTF-8"},
                stdout=out, stderr=subprocess.DEVNULL, check=True, timeout=5,
            )
            elapsed = time.perf_counter_ns() - start
        with path.open("rb") as stream:
            data = stream.read(MAX_REPORT_BYTES + 1)
        if not 0 < len(data) <= MAX_REPORT_BYTES:
            raise ValueError("matrix output size")
        if hashlib.sha256(data.rstrip(b"\n")).hexdigest() != EXPECTED_MATRIX_SHA256:
            raise ValueError("fixed matrix result differs")
    if not 0 < elapsed <= LIMIT_NS:
        raise ValueError("matrix elapsed time outside budget")
    return elapsed


def ratio(value: Fraction) -> dict[str, int]:
    return {"numerator": value.numerator, "denominator": value.denominator}


def summarize(pairs: tuple[tuple[int, int], ...]) -> dict[str, object]:
    if len(pairs) != PAIRS or any(
        type(item) is not int or not 0 < item <= LIMIT_NS for pair in pairs for item in pair
    ):
        raise ValueError("invalid matched samples")
    baselines, candidates = zip(*pairs, strict=True)
    ratios = tuple(Fraction(c, b) for b, c in pairs)
    slow = sum(r > Fraction(5, 4) for r in ratios)
    fast = sum(r < Fraction(4, 5) for r in ratios)
    # Descriptive warning, not a statistical claim or flaky CI regression gate.
    if slow >= 6:
        disposition = "CONSISTENT_SLOWDOWN_REVIEW"
    elif fast >= 6:
        disposition = "CONSISTENT_SPEEDUP_REVIEW"
    else:
        disposition = "NO_CONSISTENT_25_PERCENT_RATIO_SHIFT"
    return {
        "baseline_ns": list(baselines), "candidate_ns": list(candidates),
        "baseline_median_ns": int(median(baselines)),
        "candidate_median_ns": int(median(candidates)),
        "baseline_max_ns": max(baselines), "candidate_max_ns": max(candidates),
        "median_paired_candidate_over_baseline": ratio(median(ratios)),
        "slower_than_1_25_count": slow, "faster_than_0_8_count": fast,
        "disposition": disposition,
    }


def measure(baseline: Path, candidate: Path, candidate_revision: str) -> dict[str, object]:
    base_source = check_checkout(baseline, BASELINE)
    candidate_source = check_checkout(candidate, candidate_revision)
    if base_source == candidate_source:
        raise ValueError("distinct source directories required")
    # AB/BA crossover balances ordering; warmup results must also match.
    sample(base_source)
    sample(candidate_source)
    pairs: list[tuple[int, int]] = []
    for index in range(PAIRS):
        if index % 2 == 0:
            b, c = sample(base_source), sample(candidate_source)
        else:
            c, b = sample(candidate_source), sample(base_source)
        pairs.append((b, c))
    check_checkout(baseline, BASELINE)
    check_checkout(candidate, candidate_revision)
    report = {
        "schema": "hive-matched-benchmark-v1",
        "authority": "SYNTHETIC_REVIEW_ONLY",
        "external_readiness": "NOT_TESTED",
        "baseline_revision": BASELINE, "candidate_revision": candidate_revision,
        "workload_sha256": EXPECTED_MATRIX_SHA256,
        "python": platform.python_version(), "platform": platform.system(),
        "machine": platform.machine(), "logical_cpu_count": os.cpu_count(),
        "pair_order": ["AB" if i % 2 == 0 else "BA" for i in range(PAIRS)],
        "sample_limit_ns": LIMIT_NS, "measurements": summarize(tuple(pairs)),
        "statistical_significance_verified": False,
        "result": "MATCHED_SYNTHETIC_WORKLOAD",
    }
    encoded = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    return {**report, "report_sha256": hashlib.sha256(encoded).hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        report = measure(args.baseline, args.candidate, args.revision)
    except (ValueError, OSError, subprocess.SubprocessError):
        print("MATCHED_BENCHMARK_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
