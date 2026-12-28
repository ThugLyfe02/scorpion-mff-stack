import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scorpion.paper_release_checks import (
    CI_STEPS,
    ci_blockers,
    contention_blockers,
    historical_blockers,
    numeric,
    object_json,
    read_pinned,
)

REVISION = "a" * 40


def ci_fixture():
    run = {"id": 1, "run_attempt": 2, "head_sha": REVISION,
           "name": "ci", "status": "completed", "conclusion": "success"}
    jobs = {"total_count": 1, "jobs": [
        {"id": 2, "run_id": 1, "run_attempt": 2, "head_sha": REVISION,
         "name": "test (3.13)", "status": "completed", "conclusion": "success",
         "steps": [{"name": step, "conclusion": "success"} for step in CI_STEPS]},
    ]}
    return run, jobs


def hyperion_fixture():
    return {
        "authority": "SYNTHETIC_LOCAL_CONTENTION_ONLY",
        "authorizes_orders": False,
        "phases": [
            {"mode": mode, "state_sha256": "a" * 64, "receipt_order_verified": True,
             "research_batches": 2 if mode != "BASELINE" else 0,
             "research_cpu_ns": 100 if mode != "BASELINE" else 0,
             "core_us": [1000] * 1000, "durable_us": [10000] * 100,
             "receipt_us": [2000] * 100}
            for mode in ("BASELINE", "ARENA_LOAD", "ARENA_LOAD", "BASELINE")
        ],
    }


class ReleaseChecksTests(unittest.TestCase):
    def test_pin_and_json_reject_tamper_duplicate_and_nonfinite(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "evidence.json"
            raw = b'{"x":1}'
            path.write_bytes(raw)
            pin = hashlib.sha256(raw).hexdigest()
            self.assertEqual(object_json(read_pinned(path, pin)), {"x": 1})
            path.write_bytes(b'{"x":2}')
            with self.assertRaises(ValueError):
                read_pinned(path, pin)
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'[]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                object_json(raw)

    def test_ci_full_roster(self):
        run, jobs = ci_fixture()
        self.assertEqual(ci_blockers(run, jobs, REVISION), ())

    def test_ci_stale_revision(self):
        run, jobs = ci_fixture()
        run["head_sha"] = "b" * 40
        self.assertIn("ci_exact_head_not_successful", ci_blockers(run, jobs, REVISION))

    def test_ci_skip_test(self):
        run, jobs = ci_fixture()
        jobs["jobs"][0]["steps"][2]["conclusion"] = "skipped"
        self.assertIn("ci_required_step_missing_or_failed:pytest",
                      ci_blockers(run, jobs, REVISION))

    def test_ci_retry_and_pagination(self):
        run, jobs = ci_fixture()
        jobs["jobs"][0]["run_attempt"] = 1
        jobs["total_count"] = 2
        self.assertEqual(ci_blockers(run, jobs, REVISION),
                         ("ci_job_scope_or_failure", "ci_jobs_incomplete"))

    def test_ci_duplicate_job_rejected(self):
        run, jobs = ci_fixture()
        jobs["jobs"].append(jobs["jobs"][0])
        jobs["total_count"] = 2
        self.assertIn("ci_duplicate_job", ci_blockers(run, jobs, REVISION))

    def test_ci_missing_job(self):
        run, jobs = ci_fixture()
        jobs["jobs"][0]["name"] = "unrelated"
        self.assertIn("ci_required_test_job_missing_or_duplicate",
                      ci_blockers(run, jobs, REVISION))

    def test_exact_ten_percent_boundary(self):
        report = hyperion_fixture()
        report["phases"][1]["core_us"] = [1100] * 1000
        report["phases"][2]["core_us"] = [1100] * 1000
        self.assertEqual(contention_blockers(report), ())
        report["phases"][2]["core_us"] = [1101] * 1000
        self.assertIn("benchmark_interference_p99:core_us", contention_blockers(report))

    def test_raw_measurements_override_claimed_summary(self):
        report = hyperion_fixture()
        report["loaded_durable"] = {"p99_us": 10}
        report["phases"][1]["durable_us"] = [150001] * 100
        self.assertIn("benchmark_absolute_p99:durable_us", contention_blockers(report))

    def test_state_divergence_and_no_pressure(self):
        report = hyperion_fixture()
        report["phases"][1]["state_sha256"] = "b" * 64
        report["phases"][1]["research_batches"] = 1
        report["phases"][2]["receipt_order_verified"] = False
        self.assertEqual(contention_blockers(report), (
            "benchmark_behavior_divergence", "benchmark_load_not_demonstrated",
            "benchmark_receipt_integrity",
        ))

    def test_unmatched_and_insufficient_samples(self):
        report = hyperion_fixture()
        report["phases"][1]["core_us"].append(1000)
        self.assertIn("benchmark_unmatched_sample_counts", contention_blockers(report))
        report["phases"][1]["durable_us"] = [1]
        with self.assertRaises(ValueError):
            contention_blockers(report)

    def test_reject_boolean_and_negative_sample(self):
        for value in (True, -1, 1.5, "1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                numeric(value)

    def test_historical_roster_and_arithmetic(self):
        report = {
            "schema": "scorpion.historical-handoff-review.v1",
            "status": "DEVELOPMENT_INVENTORY_REVIEW_REQUIRED",
            "usage": "HISTORICAL_DEVELOPMENT_ONLY",
            "holdout_eligible": False, "authorizes_orders": False,
            "blockers": [], "missing_names": [], "unexpected_names": [],
            "expected_archives": 2, "present_archives": 2,
            "corpus": {
                "archive_pins": ["a" * 64, "b" * 64],
                "audit_pins": ["c" * 64, "d" * 64],
                "usage": "HISTORICAL_DEVELOPMENT_ONLY",
                "holdout_eligible": False, "authorizes_orders": False,
                "call_rows": 10, "unique_exact_call_records": 8,
                "repeated_exact_call_records": 2,
            },
        }
        self.assertEqual(historical_blockers(report), ())
        report["corpus"]["repeated_exact_call_records"] = 0
        self.assertEqual(historical_blockers(report), ("historical_corpus_count_mismatch",))
        report["missing_names"] = ["lost.zip"]
        self.assertEqual(historical_blockers(report),
                         ("historical_handoff_incomplete_or_wrong_scope",))

    def test_round_trip_json(self):
        report = hyperion_fixture()
        self.assertEqual(contention_blockers(object_json(json.dumps(report).encode())), ())


if __name__ == "__main__":
    unittest.main()
