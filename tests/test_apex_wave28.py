from __future__ import annotations

import json
import unittest
from dataclasses import replace

import test_apex_wave24 as wave24
import test_apex_wave27 as wave27
from test_apex_wave5 import HEX, key, sign

from scorpion.apex_economic_reservation import consume
from scorpion.apex_economic_witness import (
    Cohort,
    Estimate,
    Fold,
    Policy,
    ReviewedFold,
    Witness,
    model_pin,
    review,
    validate,
)
from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_native import NS
from scorpion.apex_native_decision_audit import Capture
from scorpion.apex_opportunity_admission import Admission
from scorpion.apex_opportunity_tournament import Estimate as ForecastEstimate
from scorpion.apex_opportunity_tournament import evaluate
from scorpion.apex_review_coordinator import Dossier
from scorpion.apex_wave28_cli import history
from scorpion.provenance import canonical_json, stable_hash


class EconomicWitnessTests(unittest.TestCase):
    def setUp(self):
        self.f = wave27.OpportunityTests()
        self.f.setUp()
        self.cu = key("CUSTODIAN", "economic")
        self.rs = key("RESEARCHER", "history-review")
        self.keys = dict(self.f.keys, **{x[1].key_id: x[1] for x in (self.cu, self.rs)})
        self.bundles = []
        self.inputs = []
        for n in range(4):
            b, raw = self.fold(n, estimate=11000 if n == 1 else 10000)
            self.bundles.append(b)
            self.inputs.append(dict(tournament=raw, admission=None))
        self.p = Policy(HEX, HEX, model_pin(self.bundles[0].protocol),
                        tuple(Fold(stable_hash(b.campaign), stable_hash(b.protocol),
                                   "TRAIN" if n < 2 else "HOLDOUT")
                              for n, b in enumerate(self.bundles)),
                        2, 2, 2, 100, 0, 1000, 20, 100)
        self.seal = sign(self.cu, "apex-economic-witness-policy", 90, stable_hash(self.p))

    def fold(self, n, estimate=10000, thin=False):
        f = self.f
        shift = n*1000
        c = replace(f.c, identity=f"fold{n}", starts_ms=f.c.starts_ms+shift,
                    expires_ms=f.c.expires_ms+shift,
                    contracts=tuple(replace(x, start_ms=x.start_ms+shift,
                                            end_ms=x.end_ms+shift) for x in f.c.contracts),
                    intents=tuple(replace(i, created_ms=i.created_ms+shift,
                                          expires_ms=i.expires_ms+shift, signal=f"{i.signal}-{n}")
                                  for i in f.c.intents))
        p = replace(f.p, campaign_sha256=stable_hash(c),
                    windows=(replace(f.p.windows[0], clock_ms=120+shift),),
                    deadline_ms=600+shift)
        q = replace(f.q, expires_ms=200+shift)
        fc = replace(f.forecast, estimates=tuple(
            ForecastEstimate(e.alternative, estimate if e.baseline_net_lower_cents == 10000
                             else e.baseline_net_lower_cents) for e in f.forecast.estimates))
        b = f.b
        pin = stable_hash(p)
        seal = sign(f.cu, "apex-opportunity-protocol", 99+shift, pin)
        qc = sign(f.qu, "apex-entry-qualification", 98+shift, stable_hash(q))
        fs = (fc, sign(f.forecaster, "apex-opportunity-forecast", 119+shift, stable_hash((pin, fc))))
        bs = (b, sign(f.ar, "apex-opportunity-burden", 119+shift, stable_hash((pin, b))))
        cap = f.capture(thin)
        records = tuple(replace(r, event_ns=r.event_ns+shift*NS, recv_ns=r.recv_ns+shift*NS)
                        for r in cap.records)
        segments = tuple(replace(s, start_ns=s.start_ns+shift*NS, end_ns=s.end_ns+shift*NS,
                                 normalized_records_sha256=stable_hash(records),
                                 original_export_sha256=stable_hash(("export", n)))
                         for s in cap.segments)
        capture = Capture(segments, records, sign(f.md, "apex-native-capture-review", 510+shift,
                          stable_hash((c.contracts, segments, stable_hash(records)))))
        r = evaluate(c, p, seal, q, qc, (fs,), (bs,), capture, self.keys, p.deadline_ms)
        # Synthetic signed-report-shaped admission for exercising the pure join.
        # The CLI path never accepts this in place of recomputing an admission.
        av = (r.report_sha256, HEX, HEX, HEX, 2, 3000, 0, (), ("LIVE_UNVERIFIED",),
              "EVIDENCE_READY_FOR_INDEPENDENT_HUMAN_REVIEW_NOT_LIVE")
        ad = Admission(*av, stable_hash(("apex-opportunity-admission-v1", av))) if n >= 2 else None
        raw = dict(campaign=c, protocol=p, seal=seal, qualification=q, qualification_claim=qc,
                   forecasts=[dict(forecast=fs[0], claim=fs[1])],
                   burdens=[dict(burden=bs[0], claim=bs[1])], capture=capture)
        return ReviewedFold(c, p, r, ad), raw

    def validate(self, folds=None):
        return validate(self.p, self.seal, self.cu[1], tuple(folds or self.bundles), 3610)

    def test_frozen_haircut_and_matched_holdout(self):
        h = self.validate()
        self.assertFalse(h.blockers)
        result = h.cohorts[0]
        self.assertEqual(result.haircut_cents, 2500)
        self.assertEqual(result.minimum_holdout_adjusted_score, 6300)
        self.assertEqual(result.holdout_miss_upper_bps, 0)
        self.assertEqual(result.leave_one_campaign_out_mean.numerator, 7300)
        self.assertFalse(result.blockers)
        changed, _ = self.fold(3, estimate=13000)
        h = self.validate([*self.bundles[:3], changed])
        self.assertEqual(h.cohorts[0].haircut_cents, 2500)
        self.assertIn("HOLDOUT_RESIDUAL_MISS_LIMIT", h.cohorts[0].blockers)
        with self.assertRaises(ValueError):
            self.validate(list(reversed(self.bundles)))

    def test_unknown_cell_and_cli_recompute(self):
        changed, _ = self.fold(3, thin=True)
        r = self.validate([*self.bundles[:3], changed]).cohorts[0]
        self.assertEqual(r.unknown_holdout, 1)
        self.assertEqual(r.holdout_miss_upper_bps, 5000)
        self.assertIn("UNKNOWN_MATCHED_OUTCOMES", r.blockers)
        raw = json.loads(canonical_json(dict(policy=self.p, seal=self.seal, folds=self.inputs)))
        h, _, _ = history(raw, self.keys, 3610)
        self.assertIn("HOLDOUT_INDEPENDENT_ADMISSION_MISSING_OR_BLOCKED", h.blockers)
        self.assertEqual(h.cohorts[0].haircut_cents, 2500)
        raw["folds"][1]["tournament"]["capture"]["segments"][0]["original_export_sha256"] = (
            raw["folds"][0]["tournament"]["capture"]["segments"][0]["original_export_sha256"])
        with self.assertRaises(ValueError):
            history(raw, self.keys, 3610)

    def current(self, h, score=10000, quantity=10, observed=3705, blocked=False):
        f = self.f
        c = replace(f.c, identity="current", starts_ms=3700, expires_ms=3900,
                    contracts=tuple(replace(x, start_ms=3600, end_ms=4000)
                                    for x in f.c.contracts),
                    intents=(replace(f.c.intents[0], signal="new", created_ms=3701,
                                     expires_ms=3800, quantity=quantity),))
        i = c.intents[0]
        vv = (stable_hash(c), stable_hash(i), HEX, HEX, HEX, HEX, 3710, 3720,
              1, 20, 0, 100, (), "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        v = Verdict(*vv, stable_hash(("apex-entry-verdict-v1", vv)))
        dv = (stable_hash(c), stable_hash(i), HEX, v.report_sha256, HEX, 3710, 3720,
              10, 10, 10, None, ("BLOCKED",) if blocked else (), (),
              "ABSTAIN" if blocked else "PAPER_CANDIDATE_FOR_HUMAN_REVIEW")
        d = Dossier(*dv, stable_hash(("apex-paper-review-dossier-v1", dv)))
        e = Estimate(stable_hash(c), stable_hash(i), h.report_sha256,
                     self.p.model_sha256, score)
        hc = sign(self.rs, "apex-economic-witness-history-review", 3610, h.report_sha256)
        ec = sign(f.forecaster, "apex-economic-witness-estimate", observed, stable_hash(e))
        return review(c, i.identity, d, v, self.p, self.bundles[-1].protocol, h, hc,
                      e, ec, self.keys, 3710)

    def test_current_witness_abstains_on_cohort_or_original_gate(self):
        h = self.validate()
        r = self.current(h)
        self.assertEqual(r.adjusted_score_cents, 6300)
        self.assertEqual(r.disposition, "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW")
        self.assertFalse(r.authorizes_orders)
        self.assertFalse(r.authorizes_live_activation)
        self.assertIn("ADJUSTED_CURRENT_SCORE_BELOW_FLOOR", self.current(h, score=1000).blockers)
        self.assertIn("NO_MATCHED_IMMEDIATE_ECONOMIC_COHORT", self.current(h, quantity=1).blockers)
        self.assertIn("EXISTING_PAPER_REVIEW_NOT_READY", self.current(h, blocked=True).blockers)
        with self.assertRaises(ValueError):
            self.current(h, observed=3711)



class EconomicShadowTests(unittest.TestCase):
    def setUp(self):
        f = wave24.ShadowReservationTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        values = (f.d.report_sha256, HEX, HEX, Cohort("MNQ", 1, 10, 0, 100),
                  120, 125, 1000, (), "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW")
        self.w = Witness(*values, stable_hash(("apex-economic-witness-v1", values)))
        self.claim = sign(f.r, "apex-economic-shadow-review", 121,
                          stable_hash((self.w, f.d, f.v, f.e)))

    def submit(self, clock, witness=None):
        f = self.f
        return consume(f.path, f.c, f.approval, f.r[1], f.o[1], f.cp, f.pc,
                       f.d, f.v, witness or self.w, self.claim, f.rc, f.e, f.ec, clock)

    def test_economic_expiry_rolls_back_after_insert(self):
        times = iter((123, 124, 125))
        with self.assertRaises(ValueError):
            self.submit(lambda: next(times))
        self.assertEqual(self.f.current().sequence, 0)

    def test_signed_shadow_consumption_and_no_live_authority(self):
        with self.assertRaises(ValueError):
            self.submit(lambda: 123, replace(self.w, adjusted_score_cents=2000))
        r = self.submit(lambda: 123)
        self.assertFalse(r.authorizes_orders)
        self.assertFalse(r.authorizes_live_activation)
        self.assertEqual(self.f.current().reserved_entry_micro, 10)
        with self.assertRaises(ValueError):
            self.submit(lambda: 123)


if __name__ == "__main__":
    unittest.main()
