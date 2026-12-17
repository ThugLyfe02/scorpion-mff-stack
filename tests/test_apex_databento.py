from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from scorpion.apex_acquisition import Acquisition, AcquisitionPolicy, Request
from scorpion.apex_databento import _write_private, collect_estimates, probe
from scorpion.provenance import stable_hash

HEX = "a" * 64


def fixture():
    policy = AcquisitionPolicy(("mbp-1",), 0, 0, 1000, 10, 100, 10000, 100)
    payload = ("NQH2027", 42, "mbp-1", 1000, 2000, ("signal-1",))
    req = Request(stable_hash(("apex-metadata-request-v1", payload)), *payload)
    material = (HEX, HEX, stable_hash(policy), (req,), (), 1000, 1000)
    acquisition = Acquisition(*material, stable_hash(("apex-acquisition-v1", material)))
    return acquisition, policy


class Metadata:
    def __init__(self):
        self.calls = []
        self.cost = "0.0000011"
        self.size = 800
        self.count = 10

    def get_cost(self, **kwargs):
        self.calls.append(("cost", kwargs))
        return self.cost

    def get_billable_size(self, **kwargs):
        self.calls.append(("size", kwargs))
        return self.size

    def get_record_count(self, **kwargs):
        self.calls.append(("count", kwargs))
        return self.count

    def list_datasets(self):
        return ["GLBX.MDP3"]

    def list_schemas(self, *, dataset):
        return ["mbp-1", "trades"]

    def get_dataset_range(self, *, dataset):
        return {"start": "2025-01-01", "end": "2026-12-01"}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.metadata = Metadata()
        self.client = SimpleNamespace(metadata=self.metadata)
        self.acq, self.policy = fixture()

    def test_exact_parameters_and_ceil(self):
        run = collect_estimates(self.client, self.acq, self.policy, lambda: 3000)
        self.assertEqual(run.review.status, "ESTIMATES_WITHIN_DECLARED_CAPS")
        self.assertEqual(run.estimates[0].microusd, 2)
        self.assertEqual([x[0] for x in self.metadata.calls], ["cost", "size", "count"])
        self.assertEqual(self.metadata.calls[0][1], {
            "dataset": "GLBX.MDP3", "schema": "mbp-1", "symbols": ["42"],
            "stype_in": "instrument_id", "start": 1000000000, "end": 2000000000,
        })
        self.assertFalse(run.authorizes_download)

    def test_tampered_plan_is_rejected_before_network(self):
        with self.assertRaises(ValueError):
            collect_estimates(self.client, replace(self.acq, report_sha256=HEX),
                              self.policy, lambda: 3000)
        self.assertEqual(self.metadata.calls, [])

    def test_invalid_costs_fail_closed(self):
        for cost in ("NaN", "-1", "Infinity", "garbage"):
            self.metadata.cost = cost
            run = collect_estimates(self.client, self.acq, self.policy, lambda: 3000)
            self.assertEqual(run.review.status, "BLOCKED")
            self.assertEqual(run.failures[0].reason, "PROVIDER_ESTIMATE_FAILED")
            self.assertEqual(run.estimates, ())

    def test_stale_and_budget(self):
        clock = iter([3000, 3001, 3200])
        result = collect_estimates(self.client, self.acq, self.policy, lambda: next(clock))
        self.assertIn("STALE_OR_FUTURE_ESTIMATE", result.review.blockers)
        self.metadata.cost = "0.001"
        result = collect_estimates(self.client, self.acq, self.policy, lambda: 3000)
        self.assertIn("COST_CAP", result.review.blockers)

    def test_noninteger_size(self):
        self.metadata.size = True
        run = collect_estimates(self.client, self.acq, self.policy, lambda: 3000)
        self.assertEqual(run.estimates, ())

    def test_provider_exception_not_exposed(self):
        def fail(**kwargs):
            raise RuntimeError("synthetic sensitive marker")

        self.metadata.get_cost = fail
        result = collect_estimates(self.client, self.acq, self.policy, lambda: 3000)
        self.assertNotIn("synthetic sensitive marker", str(result))
        self.assertIn("MISSING_ESTIMATES", result.review.blockers)

    def test_probe_separates_catalog_from_live_entitlement(self):
        result = probe(self.client, lambda: 3000)
        self.assertEqual(result.datasets[0].status, "HISTORICAL_METADATA_RETURNED")
        self.assertEqual(result.datasets[1].status, "NOT_IN_CATALOG")
        self.assertFalse(result.verifies_live_entitlement)

    def test_output_is_exclusive_private(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            _write_private(path, {"result": "test"})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                _write_private(path, {"result": "changed"})


if __name__ == "__main__":
    unittest.main()
