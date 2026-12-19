from __future__ import annotations

import json
import unittest
from dataclasses import replace

import test_apex_wave21 as wave21
from test_apex_wave5 import HEX, sign

from scorpion.apex_native import TICK_NANO
from scorpion.apex_native_decision_audit import Capture
from scorpion.apex_replication_audit import ChallengeProtocol, challenge
from scorpion.apex_wave22_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class ReplicationTests(unittest.TestCase):
    def setUp(self):
        self.f = wave21.NativeDecisionTests()
        self.f.setUp()
        self.policy = ChallengeProtocol(stable_hash(self.f.cp), (1, 10), 200, 2)
        self.seal = sign(self.f.cu, "apex-replication-protocol", 98, stable_hash(self.policy))
        self.forecasts = tuple(self.f.forecast(i, 8000) for i in self.f.c.intents)

    def second(self, source=None, divergent=False):
        c = source or self.f.capture
        records = c.records
        if divergent:
            records = tuple(replace(r, bid_nano=r.bid_nano-40*TICK_NANO,
                                    ask_nano=r.ask_nano-40*TICK_NANO)
                            if r.event_ns >= 141*1000000 else r for r in records)
        s = replace(c.segments[0], normalized_records_sha256=stable_hash(records))
        proof = sign(self.f.ob, "apex-native-capture-review", 300,
                     stable_hash((self.f.c.contracts, (s,), stable_hash(records))))
        return Capture((s,), records, proof)

    def run_report(self, secondary=None, policy=None, seal=None):
        f = self.f
        return challenge(f.c, f.cp, f.seal, policy or self.policy, seal or self.seal,
                         f.cu[1], self.forecasts, f.rs[1], f.capture, f.md[1],
                         secondary or self.second(), f.ob[1], 600)

    def test_stress_flip_and_reused_export(self):
        r = self.run_report()
        self.assertTrue(r.duplicate_records)
        self.assertEqual(r.shared_export_hashes, (HEX,))
        self.assertEqual(len(r.rows), 3)
        self.assertEqual(r.mismatched_cells, 0)
        self.assertEqual(r.unavailable_cells, 0)
        self.assertEqual(r.unstable_labels, 2)
        self.assertEqual(r.rows[0].cells[0].primary.net_cents, 7500)
        self.assertEqual(r.rows[0].cells[1].primary.net_cents, -1500)
        self.assertIsNone(r.rows[0].robust_label)
        self.assertEqual(r.rows[2].robust_label, 0)
        self.assertIsNone(r.leave_one_component_out_upper)
        self.assertFalse(r.authorizes_orders)
        self.assertFalse(r.proves_capture_independence)
        self.assertIn("INVESTIGATE_SHARED_CAPTURE_PROVENANCE", r.findings)
        self.assertIn("COLLECT_NONOVERLAPPING_RESEARCH_WINDOWS", r.findings)

    def test_divergent_or_missing_capture(self):
        r = self.run_report(self.second(divergent=True))
        self.assertFalse(r.duplicate_records)
        self.assertEqual(r.mismatched_cells, 6)
        self.assertEqual(r.unstable_labels, 3)
        thin = self.run_report(self.second(self.f.make_capture(thin=True)))
        self.assertEqual(thin.unavailable_cells, 6)
        self.assertEqual(thin.unstable_labels, 3)
        self.assertEqual(thin.rows[0].spread_regime, "UNKNOWN")

    def test_temporal_split_and_component_deletion(self):
        f = self.f
        i, j, k = f.c.intents
        f.c = replace(f.c, intents=(i, j, replace(k, created_ms=205, expires_ms=260)))
        f.cp = replace(f.cp, campaign_sha256=stable_hash(f.c))
        f.seal = sign(f.cu, "apex-calibration-protocol", 99, stable_hash(f.cp))
        self.policy = replace(self.policy, calibration_sha256=stable_hash(f.cp))
        self.seal = sign(f.cu, "apex-replication-protocol", 98, stable_hash(self.policy))
        self.forecasts = (f.forecast(i, 8000), f.forecast(j, 8000),
                          f.forecast(f.c.intents[2], 8000, ms=214))
        report = self.run_report()
        self.assertEqual([r.component for r in report.rows], [1, 1, 2])
        self.assertEqual([r.epoch for r in report.rows], ["EARLY", "EARLY", "LATE"])
        self.assertIsNotNone(report.leave_one_component_out_upper)
        self.assertIsNotNone(report.late_minus_early_lower)
        self.assertIsNotNone(report.late_minus_early_upper)
        self.assertNotIn("COLLECT_BOTH_PREDECLARED_EPOCHS", report.findings)

    def test_scope_and_cli(self):
        with self.assertRaises(ValueError):
            self.run_report(policy=replace(self.policy, stress_ticks=(1, 20)))
        late = sign(self.f.cu, "apex-replication-protocol", 100, stable_hash(self.policy))
        with self.assertRaises(ValueError):
            self.run_report(seal=late)
        with self.assertRaises(ValueError):
            self.run_report(secondary=self.f.capture)
        f = self.f
        data = dict(campaign=f.c, calibration=f.cp, calibration_seal=f.seal,
                    challenge=self.policy, challenge_seal=self.seal, forecaster=f.rs[1].key_id,
                    forecasts=[dict(forecast=p, claim=c) for p, c in self.forecasts],
                    primary=f.capture, secondary=self.second())
        keys = {x[1].key_id: x[1] for x in (f.cu, f.rs, f.md, f.ob)}
        self.assertEqual(execute(json.loads(canonical_json(data)), keys, 600), self.run_report())
