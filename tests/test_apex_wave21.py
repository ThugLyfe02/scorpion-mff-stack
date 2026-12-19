from __future__ import annotations

import json
import unittest
from dataclasses import replace
from fractions import Fraction

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import fixture

from scorpion.apex_decision_accountability import Decision, Outcome, Protocol
from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_native import NS, TICK_NANO, NativePolicy, NativeRecord, Segment
from scorpion.apex_native_decision_audit import (
    CalibrationProtocol,
    Capture,
    Forecast,
    Model,
    Replay,
    _loss_bounds,
    _overlap,
    calibrate,
    reconstruct,
)
from scorpion.apex_transfer import Rational
from scorpion.apex_wave21_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class NativeDecisionTests(unittest.TestCase):
    def setUp(self):
        c, _, self.reviewer, _ = fixture()
        i = c.intents[0]
        self.c = replace(c, intents=(i, replace(i, identity="i2", signal="s2"),
                                    replace(i, identity="i3", signal="s3", side=-1)))
        self.cu = key("CUSTODIAN", "cust")
        self.md = key("MARKET_DATA_REVIEWER", "md")
        self.ob = key("MARKET_DATA_REVIEWER", "ob")
        self.rs = key("RESEARCHER", "rs")
        self.model = Model(NativePolicy(0, 5*NS, 10*NS, 4*NS), 1)
        self.capture = self.make_capture()
        self.cp = CalibrationProtocol(stable_hash(self.c), HEX, self.model, 10, 20, 5000, 600)
        self.seal = sign(self.cu, "apex-calibration-protocol", 99, stable_hash(self.cp))

    def make_capture(self, gap=False, thin=False):
        times = (101, 111, 121, 130, 139, 141, 143, 150, 216, 225, 235, 236)
        if gap:
            times = tuple(t for t in times if t not in (130, 139))
        rows = tuple(NativeRecord("seg", k, 1, 2, k, t*NS, t*NS, 128, 0,
                                  (1000+t-121)*TICK_NANO, (1001+t-121)*TICK_NANO,
                                  1 if thin else 20, 20)
                     for k, t in enumerate(times, 1))
        s = Segment("seg", "MNQH2027", 1, 2, 100*NS, 300*NS, len(rows), HEX,
                    stable_hash(rows), HEX)
        claim = sign(self.md, "apex-native-capture-review", 300,
                     stable_hash((self.c.contracts, (s,), stable_hash(rows))))
        return Capture((s,), rows, claim)

    def forecast(self, i, p, ms=119):
        f = Forecast(i.identity, stable_hash(i), p)
        return f, sign(self.rs, "apex-calibration-forecast", ms,
                       stable_hash((stable_hash(self.cp), f)))

    def run_cal(self, forecasts=(), capture=None):
        return calibrate(self.c, self.cp, self.seal, self.cu[1], forecasts, self.rs[1],
                         capture or self.capture, self.md[1], 600)

    def test_fixed_anchor_calibration_and_cost_decomposition(self):
        fs = (self.forecast(self.c.intents[0], 8000), self.forecast(self.c.intents[2], 2000))
        report = self.run_cal(fs)
        self.assertEqual(report.missing_forecasts, 1)
        self.assertEqual(report.missing_labels, 0)
        self.assertEqual((report.overlap_components, report.peak_concurrent_windows), (1, 3))
        # Long: 20 ticks gross midpoint, 3 ticks friction plus two fees.
        row = report.rows[0]
        self.assertEqual((row.path.entry_ns, row.path.exit_ns), (121*NS, 141*NS))
        self.assertEqual(row.path.net_cents, 7500)
        self.assertEqual(row.path.midpoint_net_twice_cents, 20000)
        self.assertEqual(row.path.friction_twice_cents, 5000)
        self.assertEqual(report.rows[2].label, 0)
        self.assertEqual(report.brier_lower, Rational.of(Fraction(8, 300)))
        self.assertEqual(report.brier_upper, Rational.of(Fraction(108, 300)))
        self.assertFalse(report.authorizes_orders)
        data = dict(campaign=self.c, protocol=self.cp, seal=self.seal, capture=self.capture,
                    forecaster=self.rs[1].key_id,
                    forecasts=[dict(forecast=f, claim=c) for f, c in fs])
        keys = {x[1].key_id: x[1] for x in (self.cu, self.md, self.rs)}
        self.assertEqual(execute("calibrate", json.loads(canonical_json(data)), keys, 600), report)

    def test_unknown_paths_and_forecast_timing(self):
        f = self.forecast(self.c.intents[0], 8000)
        for capture in (self.make_capture(gap=True), self.make_capture(thin=True)):
            report = self.run_cal((f,), capture)
            self.assertEqual(report.missing_labels, 3)
            self.assertEqual(report.bins[0].frequency_lower, Rational(0, 1))
            self.assertEqual(report.bins[0].frequency_upper, Rational(1, 1))
        for fs in ((f, f), (self.forecast(self.c.intents[0], 8000, ms=120),),
                   ((replace(f[0], probability_bps=9999), f[1]),)):
            with self.assertRaises(ValueError):
                self.run_cal(fs)
        self.assertEqual(_loss_bounds(None, None, 5000), (0, 100000000, -25000000, 75000000))
        self.assertEqual(_overlap([(1, 3), (3, 4), (8, 9)]), (2, 2))

    def test_wave20_reconstruction_detects_fabricated_outcome(self):
        p = Protocol(stable_hash(self.c), self.model.pin, 20, 10000, 600)
        seal = sign(self.cu, "apex-accountability-protocol", 99, stable_hash(p))
        i = self.c.intents[0]
        values = (stable_hash(self.c), stable_hash(i), HEX, HEX, HEX, HEX,
                  119, 140, 1, 20, 1, 100, (), "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        v = Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))
        d = Decision(i.identity, v, sign(self.reviewer, "apex-accountability-decision", 120,
                                        stable_hash((stable_hash(p), i.identity, v))))
        replay = Replay(self.c, self.model, self.capture, self.md[1])
        o = Outcome(i.identity, stable_hash(i), self.model.pin, 120, 140, replay.pin, 7500)

        def run(outcome):
            proof = sign(self.ob, "apex-accountability-outcome", 301,
                         stable_hash((stable_hash(p), outcome)))
            return reconstruct(self.c, p, seal, self.cu[1], (d,), self.reviewer[1],
                               ((outcome, proof),), self.ob[1], self.model, self.capture,
                               self.md[1], 600)

        report = run(o)
        self.assertEqual(report.rows[0].status, "MODELED_VALUE_MATCH")
        self.assertEqual(report.missing_declarations, 2)
        self.assertEqual(run(replace(o, net_cents=9999)).rows[0].status, "VALUE_MISMATCH")
        self.assertEqual(run(replace(o, evidence_sha256=HEX)).rows[0].status,
                         "EVIDENCE_BINDING_MISMATCH")
        self.assertFalse(report.verifies_actual_fills)
