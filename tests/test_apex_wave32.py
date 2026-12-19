from __future__ import annotations

import json
import unittest
from dataclasses import replace
from fractions import Fraction

import test_apex_wave21 as wave21
import test_apex_wave25 as wave25
from test_apex_wave5 import HEX, key, sign

from scorpion import apex_forward_challenger as forward
from scorpion import apex_loss_attribution as attribution
from scorpion import apex_loss_experiment as experiment
from scorpion import apex_loss_memory as memory
from scorpion import apex_loss_surveillance as surveillance
from scorpion import apex_rehabilitation as rehab
from scorpion.apex_loss_recovery import Episode
from scorpion.apex_native import NS
from scorpion.apex_native_decision_audit import Capture
from scorpion.apex_wave32_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class AttributionTests(unittest.TestCase):
    def test_cash_identity_and_unknown_outcomes(self):
        f = wave25.OutcomeTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        p = attribution.Policy(stable_hash(f.c), f.f.model.pin, 20*NS, 100)
        seal = sign(f.f.cu, "apex-loss-attribution-policy", 99, stable_hash(p))
        report = attribution.evaluate(f.c, f.a, f.report(), p, seal, f.f.cu[1],
                                      f.f.model, f.f.capture, f.f.md[1])
        row = report.rows[0]
        self.assertEqual(row.actual_net_twice_cents, 1000)
        self.assertEqual(row.fees_twice_cents, 1000)
        self.assertIsNotNone(row.midpoint_net_twice_cents)
        self.assertEqual(row.actual_net_twice_cents,
                         row.midpoint_net_twice_cents-row.spread_cost_twice_cents
                         -row.fill_shortfall_twice_cents-row.fees_twice_cents)
        self.assertIsNone(row.midpoint_timing_gap_twice_cents)
        self.assertIsNone(report.rows[-1].actual_net_twice_cents)
        self.assertFalse(report.establishes_causal_attribution)
        self.assertIn("UNRESOLVED_PAPER_LIFECYCLE", report.blockers)
        tight = replace(p, max_benchmark_age_ns=1)
        unknown = attribution.evaluate(f.c, f.a, f.report(), tight,
                                       sign(f.f.cu, "apex-loss-attribution-policy", 99,
                                            stable_hash(tight)), f.f.cu[1], f.f.model,
                                       f.f.capture, f.f.md[1])
        self.assertIn("FILL_BENCHMARK_MISSING", unknown.blockers)
        self.assertIsNone(unknown.rows[0].spread_cost_twice_cents)

    def test_attribution_cli_reconstructs_from_journal(self):
        f = wave25.OutcomeTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        p = attribution.Policy(stable_hash(f.c), f.f.model.pin, 20*NS, 100)
        seal = sign(f.f.cu, "apex-loss-attribution-policy", 99, stable_hash(p))
        raw = dict(journal_audit=dict(campaign=f.c, approval=f.approval,
                                      observer_key=f.o[1].key_id, checkpoint=f.cp,
                                      checkpoint_claim=f.pc),
                   protocol=f.protocol, protocol_seal=f.ps, policy=f.policy,
                   policy_seal=f.seal, decisions=(f.decision,), snapshot=f.snap,
                   snapshot_claim=f.sc, audit_claim=f.ac, capture=f.f.capture, model=f.f.model)
        keys = {k[1].key_id: k[1] for k in (f.f.cu, f.f.md, f.r, f.o)}
        result = execute("attribute", json.loads(canonical_json(dict(
            outcome_review=raw, policy=p, seal=seal))), keys, 600, journal=f.path)
        self.assertEqual(result.rows[0].actual_net_twice_cents, 1000)


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        f = wave21.NativeDecisionTests()
        f.setUp()
        self.f = f
        self.r = key("ACCOUNT_REVIEWER", "trial-review")
        self.o = key("PAPER_OBSERVER", "trial-observer")
        self.random = key("RESEARCHER", "randomizer")
        self.baseline = stable_hash("baseline")
        self.candidate = stable_hash("candidate")
        self.slots = []
        for j in range(12):
            t = 1000*j
            c = replace(f.c, identity=f"trial{j}", starts_ms=f.c.starts_ms+t,
                        expires_ms=f.c.expires_ms+t,
                        contracts=tuple(replace(x, start_ms=x.start_ms+t,
                                                end_ms=x.end_ms+t) for x in f.c.contracts),
                        intents=tuple(replace(i, signal=f"{i.signal}-{j}", created_ms=i.created_ms+t,
                                              expires_ms=i.expires_ms+t) for i in f.c.intents))
            self.slots.append(c)
        pairs = tuple(experiment.Pair(experiment.neutral(self.slots[j]),
                                      experiment.neutral(self.slots[j+1]))
                      for j in range(0, 12, 2))
        self.design = experiment.Design(self.baseline, self.candidate, HEX,
                                        stable_hash(("apex-random-seed-v1", HEX)),
                                        pairs, 1000, 100, 500, 0, 0)
        self.seal = sign(f.cu, "apex-loss-experiment-design", 80, stable_hash(self.design))
        self.alloc = experiment.Allocation(HEX, stable_hash(self.design))
        self.ac = sign(self.random, "apex-loss-experiment-randomization", 81,
                       stable_hash(self.alloc))
        self.account_seal = sign(f.cu, "apex-loss-memory-policy", 82, HEX)
        self.cs = tuple(replace(c, strategy_sha256=self.candidate if (
            experiment.first_is_candidate(self.alloc, j//2) == (j%2 == 0)
        ) else self.baseline) for j, c in enumerate(self.slots))

    def archive(self, reverse=False, missing=False):
        records = []
        for j, c in enumerate(self.cs):
            pnl = 100 if c.strategy_sha256 == self.candidate else -100
            if reverse:
                pnl = -pnl
            i = c.intents[0]
            ep = Episode(i.identity, i.signal, i.root, f"a{j}", f"b{j}", i.created_ms+10,
                         1, 1, pnl)
            row = memory.Row(ep, c.strategy_sha256, c.seal_sha256, i.side, i.created_ms, "RANGE")
            records.append(memory.Record(HEX, j+1, HEX, stable_hash(c), c.starts_ms,
                                         c.expires_ms, c.expires_ms+1, HEX, HEX, HEX,
                                         tuple(sorted(i.signal for i in c.intents)), (row,)))
        if missing:
            records.pop()
        return memory.Memory(HEX, HEX, 12000, tuple(records), 600, 0, 100, (), HEX)

    def run_trial(self, m=None, cs=None):
        return experiment.evaluate(self.design, self.seal, self.f.cu[1], self.alloc, self.ac,
                                   self.random[1], m or self.archive(), cs or self.cs,
                                   self.account_seal, self.r[1], self.o[1], 12001)

    def test_exact_randomization_and_crossover(self):
        r = self.run_trial()
        self.assertEqual((r.exact_one_sided_tail_count, r.exact_randomization_count), (1, 64))
        self.assertFalse(r.blockers)
        self.assertFalse(r.establishes_live_causal_effect)
        self.assertFalse(r.authorizes_strategy_promotion)
        self.assertIn("TRIAL_EFFECT_FLOOR", self.run_trial(self.archive(reverse=True)).blockers)
        with self.assertRaises(ValueError):
            self.run_trial(self.archive(missing=True))
        with self.assertRaises(ValueError):
            self.run_trial(cs=tuple(reversed(self.cs)))
        self.assertEqual(experiment.exact_tail((0, 0)), (4, 4))

    def test_rehabilitation_never_releases_quarantine(self):
        trial = self.run_trial()
        m = self.archive()
        p = surveillance.Policy(HEX, (self.baseline, self.candidate), 50, 1000, 500,
                                2, 1, 1, 4000, 5000)
        ss = sign(self.f.cu, "apex-loss-surveillance-policy", 80, stable_hash(p))
        s = surveillance.evaluate(p, ss, self.f.cu[1], m,
                                  tuple(c.strategy_sha256 for c in self.cs))
        # Pure join unit test; CLI independently reconstructs every report.
        f = forward.Report(HEX, HEX, (stable_hash("independent"),), 20, 50, (), (),
                           3, 0, 300, (), HEX)
        rp = rehab.Policy(HEX, stable_hash(self.design), HEX, stable_hash(p), 2, 2)
        seal = sign(self.f.cu, "apex-rehabilitation-policy", 10, stable_hash(rp))
        r = rehab.evaluate(rp, seal, self.f.cu[1], self.design, trial, f, s, 100)
        self.assertFalse(r.blockers)
        self.assertFalse(r.authorizes_quarantine_release)
        self.assertFalse(r.authorizes_strategy_promotion)
        with self.assertRaises(ValueError):
            rehab.evaluate(rp, seal, self.f.cu[1], self.design, trial,
                           replace(f, last_campaign_ms=100), s, 100)
        adverse = replace(f, blockers=("FORWARD_UNMATCHED_PATH",))
        self.assertIn("FORWARD_UNMATCHED_PATH", rehab.evaluate(
            rp, seal, self.f.cu[1], self.design, trial, adverse, s, 100).blockers)

    def test_surveillance_keeps_peak_alert_and_overlaps(self):
        m = self.archive()
        p = surveillance.Policy(HEX, (self.baseline, self.candidate), 50, 1000, 500,
                                2, 1, 1, 2000, 5000)
        seal = sign(self.f.cu, "apex-loss-surveillance-policy", 80, stable_hash(p))
        report = surveillance.evaluate(p, seal, self.f.cu[1], m,
                                       tuple(c.strategy_sha256 for c in self.cs))
        self.assertIn("CONDITIONAL_SEQUENTIAL_DEGRADATION_ALERT", report.strategies[0].findings)
        self.assertIn("BAYESIAN_ADVERSE_RATE_CONCERN", report.strategies[0].findings)
        self.assertFalse(report.authorizes_quarantine_release)
        self.assertEqual(surveillance.beta_tail(1, 1, 2000), Fraction(4, 5))
        current, peak = surveillance.e_process((True,)*10+(False,)*10, 1000)
        self.assertGreater(peak, current)
        both_bad = self.archive(reverse=True)
        records = tuple(r if r.rows[0].strategy_sha256 == self.candidate else m.records[k]
                        for k, r in enumerate(both_bad.records))
        shared = surveillance.evaluate(p, seal, self.f.cu[1], replace(m, records=records),
                                       tuple(c.strategy_sha256 for c in self.cs))
        self.assertEqual(shared.shared_losses[0].common_roots, ("MNQ",))


class ForwardTests(unittest.TestCase):
    def test_matched_forward_capture_and_optimistic_cost_rejection(self):
        f = wave21.NativeDecisionTests()
        f.setUp()
        bundles = []
        for j in range(3):
            t = j*1000
            c = replace(f.c, identity=f"future{j}", starts_ms=f.c.starts_ms+t,
                        expires_ms=f.c.expires_ms+t,
                        contracts=tuple(replace(x, start_ms=x.start_ms+t,
                                                end_ms=x.end_ms+t) for x in f.c.contracts),
                        intents=(replace(f.c.intents[0], signal=f"s{j}",
                                         created_ms=f.c.intents[0].created_ms+t,
                                         expires_ms=f.c.intents[0].expires_ms+t),))
            records = tuple(replace(x, event_ns=x.event_ns+t*NS, recv_ns=x.recv_ns+t*NS)
                            for x in f.capture.records)
            segments = tuple(replace(x, start_ns=x.start_ns+t*NS, end_ns=x.end_ns+t*NS,
                                     original_export_sha256=stable_hash(j),
                                     normalized_records_sha256=stable_hash(records))
                             for x in f.capture.segments)
            cap = Capture(segments, records, sign(f.md, "apex-native-capture-review",
                                                  c.expires_ms+1,
                                                  stable_hash((c.contracts, segments,
                                                               stable_hash(records)))))
            bundles.append((c, cap))
        p = forward.Policy(HEX, tuple(stable_hash(c) for c, _ in bundles),
                           forward.Arm(f.model, 10, 18), forward.Arm(f.model, 10, 20),
                           3, 100, 0, 1000)
        seal = sign(f.cu, "apex-forward-challenger-policy", 90, stable_hash(p))
        r = forward.evaluate(p, seal, f.cu[1], tuple(bundles), f.md[1], 3000)
        self.assertEqual(r.matched, 3)
        self.assertGreater(r.delta_cents, 0)
        self.assertFalse(r.blockers)
        self.assertFalse(r.establishes_realized_improvement)
        with self.assertRaises(ValueError):
            replace(p, challenger=replace(p.challenger, model=replace(f.model, stress_ticks=0)))
        with self.assertRaises(ValueError):
            forward.evaluate(p, seal, f.cu[1], tuple(reversed(bundles)), f.md[1], 3000)


if __name__ == "__main__":
    unittest.main()
