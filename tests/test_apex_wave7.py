from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace

from test_apex_wave5 import HEX, acquisition_fixture
from test_apex_wave6 import native_admit, native_fixture

from scorpion.apex_acquisition import plan_acquisition
from scorpion.apex_equivalence import Exposure, MatchPolicy, PairedObservation, match_exposure
from scorpion.apex_futures import Contract
from scorpion.apex_native import NS
from scorpion.apex_runner_native import (
    AccountPolicy,
    RunnerPolicy,
    Session,
    account_survival,
    run_paths,
)
from scorpion.apex_vendor import REQUIRED, normalize_csv, quote_metadata


def export(raw=None, count=1):
    if raw is None:
        raw = (",".join(REQUIRED)+"\n1,1,2,5,100,101,128,0,"
               "250000000,500000000,10,11\n").encode()
    return normalize_csv(raw, hashlib.sha256(raw).hexdigest(), "segment", "MNQH2026",
                         1, 2, 90, 120, count, HEX)


class VendorTests(unittest.TestCase):
    def test_exact_fixed_point(self):
        result = export()
        self.assertEqual(result.records[0].recv_ns, 101)
        self.assertEqual(result.records[0].ask_nano, 500000000)
        self.assertEqual(result.records[0].flags, 128)
        self.assertFalse(result.verifies_vendor_identity)

    def test_refuse_float_wrong_id_count_and_layout(self):
        prefix = ",".join(REQUIRED)+"\n"
        for row in ("1,1,2,5,100,101,128,0,0.25,500000000,10,11",
                    "1,1,3,5,100,101,128,0,250000000,500000000,10,11",
                    "1,1,2,5,100,120,128,0,250000000,500000000,10,11",
                    "1,1,2,5,100,101,128,0,250000000,500000000,10"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                export((prefix+row+"\n").encode())
        with self.assertRaises(ValueError):
            export(count=2)

    def test_cost_adapter_is_metadata_only(self):
        class Fake:
            def __init__(self):
                self.calls = []

            def get_cost(self, **kwargs):
                self.calls.append(kwargs)
                return .0000011

            def get_billable_size(self, **kwargs):
                return 100

            def get_record_count(self, **kwargs):
                return 1

        plan, bindings, policy = acquisition_fixture()
        acquisition = plan_acquisition(plan, bindings, policy)
        fake = Fake()
        report = quote_metadata(acquisition, policy, fake, 128)
        self.assertEqual(len(fake.calls), len(acquisition.requests))
        self.assertEqual(report.estimates[0].microusd, 2)
        self.assertEqual(fake.calls[0]["stype_in"], "instrument_id")
        self.assertFalse(report.authorizes_download)
        policy = replace(policy, budget_microusd=1)
        report = quote_metadata(plan_acquisition(plan, bindings, policy), policy, Fake(), 128)
        self.assertIn("COST_CAP", report.blockers)
        self.assertIn("MISSING_ESTIMATES", report.blockers)


def runners():
    plan, _, _, segments, records, p = native_fixture()
    report = run_paths(plan, native_admit(plan, segments, records), p,
                       (RunnerPolicy("base", 10, 0, 1, 100, 0),
                        RunnerPolicy("split", 10, 5, 1, 100, 2)), "MICRO")
    return report


class RunnerTests(unittest.TestCase):
    def test_baseline_and_split_delayed_trigger(self):
        report = runners()
        row = next(r for r in report.paths if r.policy == "split" and not r.delay_ms
                   and not r.stress_ticks)
        self.assertEqual(row.state, "MODELED")
        self.assertEqual([m.event for m in row.marks], ["ENTRY", "MARK", "PARTIAL", "MARK", "STOP"])
        self.assertEqual([m.remaining for m in row.marks], [10, 10, 5, 5, 0])
        self.assertEqual(row.net_cents, 1500)
        baseline = next(r for r in report.paths if r.policy == "base" and not r.delay_ms
                        and not r.stress_ticks)
        self.assertEqual(baseline.net_cents, 2000)

    def test_equal_quantity_required(self):
        plan, _, _, segments, records, p = native_fixture()
        with self.assertRaises(ValueError):
            run_paths(plan, native_admit(plan, segments, records), p,
                      (RunnerPolicy("a", 1, 0, 1, 100, 0),
                       RunnerPolicy("b", 10, 5, 1, 100, 2)), "MICRO")

    def test_funded_trailing_versus_static(self):
        report = runners()
        sessions = (Session("s", 100*NS, 220*NS, ("call-1",)),)
        policy = AccountPolicy("STATIC", 3000, 10000, 1000, 1, 10000)
        good = account_survival(report, sessions, policy, "base", 0, 0)
        self.assertEqual(good.status, "MODELED_TARGET")
        bad = account_survival(report, sessions, replace(policy, trailing_mode="INTRADAY"),
                               "base", 0, 0)
        self.assertEqual(bad.status, "MODELED_BREACH")
        self.assertIsNotNone(bad.sessions[0].breach_ns)
        self.assertIsNone(bad.final_closed_cents)
        self.assertFalse(bad.verifies_prop_firm_rules)

    def test_consistency_and_roster(self):
        report = runners()
        sessions = (Session("s", 100*NS, 220*NS, ("call-1",)),)
        policy = AccountPolicy("STATIC", 3000, 10000, 1000, 1, 5000)
        self.assertEqual(account_survival(report, sessions, policy, "base", 0, 0).status,
                         "TARGET_NOT_REACHED")
        with self.assertRaises(ValueError):
            account_survival(report, sessions, policy, "nonexistent", 0, 0)
        with self.assertRaises(ValueError):
            account_survival(replace(report, report_sha256=HEX), sessions, policy, "base", 0, 0)


class ExposureTests(unittest.TestCase):
    def fixture(self):
        c = Contract("MNQ", "MNQH2026", 1, 10000, 50)
        e = Exposure("s", "QQQ", 1000*NS, 10, 500000, 950*NS, 951*NS)
        obs = tuple(PairedObservation(i*NS, i*NS+1, i*NS+2, value, value*10)
                    for i, value in enumerate((50000, 50500, 50200, 51000, 50300), 990))
        p = MatchPolicy(1000*NS, 100*NS, 10, 4, 9900, 1000, 100)
        return c, e, obs, p

    def test_match_and_direction(self):
        c, e, observations, p = self.fixture()
        result = match_exposure(e, c, observations, p)
        self.assertEqual(result.state, "LOCAL_LINEAR_MATCH")
        self.assertEqual(result.selected_quantity, 1)
        self.assertEqual(result.beta.numerator, 1)
        self.assertEqual(match_exposure(replace(e, delta_ppm=-500000), c, observations,
                                        p).selected_quantity, -1)

    def test_future_rejected_and_small_option_not_forced(self):
        c, e, observations, p = self.fixture()
        with self.assertRaises(ValueError):
            match_exposure(e, c, (*observations[:-1], replace(observations[-1],
                           futures_recv_ns=e.decision_ns)), p)
        result = match_exposure(replace(e, option_contracts=1), c, observations, p)
        self.assertEqual(result.state, "INTEGER_GRANULARITY_MISMATCH")
        self.assertIsNone(result.selected_quantity)

    def test_degenerate(self):
        c, e, observations, p = self.fixture()
        result = match_exposure(e, c, tuple(replace(o, futures_ticks=500000)
                                            for o in observations), p)
        self.assertEqual(result.state, "DEGENERATE_RETURNS")


class EntrypointTests(unittest.TestCase):
    def test_account_reconstructs_signed_evidence(self):
        import json
        from pathlib import Path

        from test_apex_wave5 import key, sign

        from scorpion.apex_wave7_cli import execute
        from scorpion.provenance import canonical_json, stable_hash

        plan, _, _, segments, rows, p = native_fixture()
        reviewer = key("MARKET_DATA_REVIEWER", "md")
        claim = sign(reviewer, "apex-native-capture-review", 300,
                     stable_hash((plan.contracts, segments, stable_hash(rows))))
        data = json.loads(canonical_json({
            "plan": plan, "segments": segments, "records": rows, "claim": claim,
            "native_policy": p, "policies": (RunnerPolicy("base", 10, 0, 1, 100, 0),),
            "size": "MICRO", "sessions": (Session("s", 100*NS, 220*NS, ("call-1",)),),
            "account_policy": AccountPolicy("STATIC", 3000, 10000, 1000, 1, 10000),
            "arm": "base", "delay": 0, "stress": 0,
        }))
        result = execute("account", data, Path("."), {reviewer[1].key_id: reviewer[1]})
        self.assertEqual(result.status, "MODELED_TARGET")
        data["records"][0]["bid_nano"] += 250000000
        with self.assertRaises(ValueError):
            execute("account", data, Path("."), {reviewer[1].key_id: reviewer[1]})

    def test_metadata_default_refusal(self):
        from pathlib import Path

        from scorpion.apex_wave7_cli import execute

        with self.assertRaisesRegex(ValueError, "network opt-in"):
            execute("metadata", dict(plan=None, bindings=None, policy=None, max_requests=1),
                    Path("."), {})


class CapacityTests(unittest.TestCase):
    def test_same_quote_competing_cohorts(self):
        from scorpion.apex_crowding import CapacityPolicy, CohortArrival, capacity_stress

        plan, _, _, segments, records, p = native_fixture()
        admission = native_admit(plan, segments, records)
        cohorts = (CohortArrival("a", 0, 100, 1), CohortArrival("b", 0, 100, 1))
        report = capacity_stress(plan, admission, p, cohorts, CapacityPolicy("MICRO", 5000, 0,
                                                                            20*NS))
        a, b = report.results
        self.assertEqual(a.quote_ns, b.quote_ns)
        self.assertEqual(b.prior_allocated_contracts, a.allocated_accounts)
        self.assertLessEqual(report.allocated_accounts, a.visible_contracts//2)
        self.assertEqual(report.requested_accounts, 200)
        self.assertFalse(report.verifies_real_capacity)

    def test_late_and_invalid_segment_are_unknown(self):
        from scorpion.apex_crowding import CapacityPolicy, CohortArrival, capacity_stress

        plan, _, _, segments, records, p = native_fixture()
        admission = native_admit(plan, segments, records)
        report = capacity_stress(plan, admission, p, (CohortArrival("late", 1000*NS, 100, 1),),
                                 CapacityPolicy("MICRO", 5000, 0, 20*NS))
        self.assertEqual(report.unknown_accounts, 100)
        self.assertIsNone(report.results[0].allocated_accounts)
        admission = native_admit(plan, segments, records[:-1])
        report = capacity_stress(plan, admission, p, (CohortArrival("now", 0, 100, 1),),
                                 CapacityPolicy("MICRO", 5000, 0, 20*NS))
        self.assertEqual(report.unknown_accounts, 100)
