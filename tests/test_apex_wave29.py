from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave25 as wave25
import test_apex_wave28 as wave28
from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import add, fixture

from scorpion.apex_economic_witness import Cohort, Witness
from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_loss_autopsy import autopsy
from scorpion.apex_loss_recovery import (
    Incident,
    Policy,
    Report,
    assess,
    episodes,
    recovery_clock,
    summarize,
)
from scorpion.apex_loss_reservation import consume_recovery
from scorpion.apex_paper_evidence import PaperFill
from scorpion.apex_paper_lifecycle import Checkpoint, audit, initialize
from scorpion.apex_portfolio_guard import Shock
from scorpion.apex_provider_reconcile import Snapshot, compare
from scorpion.provenance import stable_hash


class LossRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"journal"
        c, _, self.r, self.o = fixture()
        self.c = replace(c, intents=(c.intents[0], replace(c.intents[0], identity="new",
                         signal="new", quantity=2, created_ms=220, expires_ms=400)))
        self.approval = sign(self.r, "apex-paper-campaign", 90, stable_hash(self.c))
        args = self.c, self.approval, self.r, self.o
        initialize(self.path, self.c, self.approval, self.r[1], self.o[1])
        a = add(self.path, args, None, "RESERVE", "entry", 120)
        a = add(self.path, args, a, "ACK", "entry", 130, venue="v1")
        a = add(self.path, args, a, "FILL", "entry", 140, quantity=10, venue="v1",
                fill_id="f1", executed_ms=139, price_ticks=1000, fee_cents=500)
        a = add(self.path, args, a, "RESERVE", "exit", 180, leg="EXIT")
        a = add(self.path, args, a, "ACK", "exit", 190, leg="EXIT", venue="v2")
        a = add(self.path, args, a, "FILL", "exit", 200, leg="EXIT", quantity=10, venue="v2",
                fill_id="f2", executed_ms=199, price_ticks=999, fee_cents=500)
        cp = Checkpoint(stable_hash(self.c), a.sequence, a.head_sha256)
        pc = sign(self.o, "apex-paper-order-checkpoint", 225, stable_hash(cp))
        self.a = audit(self.path, self.c, self.approval, self.r[1], self.o[1], cp, pc)
        self.s = Snapshot(self.c.account, self.c.venue, "PAPER", stable_hash(self.c),
                          self.a.report_sha256, HEX, 228, 100, (), (), self.a.fills, True)
        self.sc = sign(self.o, "apex-provider-snapshot", 229, stable_hash(self.s))
        self.ac = sign(self.r, "apex-provider-audit-review", 226, self.a.report_sha256)
        self.cu = key("CUSTODIAN", "loss-cu")
        self.rs = key("RESEARCHER", "incident")
        self.keys = {k[1].key_id: k[1] for k in (self.cu, self.rs, self.r, self.o)}
        self.p = Policy(stable_hash(self.c), self.rs[1].key_id, 10, 10000, 10000,
                        10000, 5000, 3, (10000, 5000, 0), 10, 20, 30,
                        (Shock("dd", -10, -10), Shock("uu", 10, 10),
                         Shock("du", -10, 10), Shock("ud", 10, -10)), 1)
        rows, _ = episodes(self.c, self.a)
        self.incident = Incident(stable_hash((stable_hash(self.c), rows)), HEX,
                                 "REVIEWED_NO_DECLARED_CONTROL_FAILURE")

    def report(self, policy=None, incident=True, source=220, now=230):
        p = policy or self.p
        seal = sign(self.cu, "apex-post-loss-policy", 99, stable_hash(p))
        i = self.c.intents[1]
        comp = compare(self.c, self.a, self.s, self.sc, self.o[1], self.ac,
                       self.r[1], now, 20)
        vv = (stable_hash(self.c), stable_hash(i), self.a.report_sha256, comp.report_sha256,
              HEX, HEX, now, now+10, 1, 20, 0, 100, (), "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        v = Verdict(*vv, stable_hash(("apex-entry-verdict-v1", vv)))
        wv = (HEX, HEX, HEX, Cohort("MNQ", 1, 2, 0, 100), now, now+10, 1000, (),
              "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW")
        w = Witness(*wv, stable_hash(("apex-economic-witness-v1", wv)))
        ir = self.incident if incident is True else incident
        proof = sign(self.rs, "apex-post-loss-incident", 227,
                     stable_hash((stable_hash(p), ir))) if ir else None
        return assess(self.c, p, seal, self.a, self.s, self.sc, self.ac, w, v, "new",
                      source, ir, proof, self.keys, now)

    def test_loss_reduces_risk_and_requires_fresh_review(self):
        r = self.report()
        self.assertEqual(r.net_closed_cents, -1500)
        self.assertEqual((r.loss_count, r.micro_ceiling, r.stress_ceiling_cents), (1, 5, 2750))
        self.assertEqual(r.proposed_worst_stress_cents, 1100)
        self.assertEqual(r.disposition, "POST_LOSS_PAPER_REVIEW_READY")
        self.assertFalse(r.authorizes_orders)
        self.assertIn("POST_LOSS_INCIDENT_REVIEW_MISSING", self.report(incident=None).blockers)
        self.assertIn("SIGNAL_NOT_NEW_AFTER_LOSS", self.report(source=199).blockers)
        self.assertIn("POST_LOSS_COOLDOWN", self.report(
            policy=replace(self.p, cooldown_ms=40)).blockers)
        self.assertIn("POST_LOSS_INCIDENT_REVIEW_STALE_OR_WRONG_ROSTER", self.report(
            incident=replace(self.incident, loss_set_sha256=HEX)).blockers)
        self.assertIn("POST_LOSS_CONTROL_FAILURE_OR_UNRESOLVED", self.report(
            incident=replace(self.incident, disposition="CONTROL_FAILURE")).blockers)
        r = self.report(policy=replace(self.p, single_loss_limit_cents=1500))
        self.assertEqual((r.micro_ceiling, r.stress_ceiling_cents), (0, 0))
        self.assertIn("CAMPAIGN_LOSS_BUDGET_EXHAUSTED", r.blockers)
        with self.assertRaises(ValueError):
            replace(self.p, reduction_bps_by_loss=(10000, 5000, 6000, 0))

    def test_reentry_does_not_wash_loss_and_recovery_is_descriptive(self):
        fills = (
            PaperFill("a", "a", "i", "ENTRY", 1, 5, 1000, 250, 120, 121),
            PaperFill("b", "b", "i", "EXIT", -1, 5, 999, 250, 125, 126),
            PaperFill("c", "c", "i", "ENTRY", 1, 5, 1000, 250, 130, 131),
            PaperFill("d", "d", "i", "EXIT", -1, 5, 1010, 250, 135, 136),
        )
        rows, opened = episodes(self.c, replace(self.a, fills=fills))
        self.assertFalse(opened)
        self.assertEqual(tuple(r.net_cents for r in rows), (-750, 2000))
        self.assertEqual(summarize(rows), (750, 1250, 1250, 750, 1, 1))
        self.assertEqual(recovery_clock(rows), (0, None, (10,)))
        tied = (rows[0], replace(rows[1], closed_observed_ms=rows[0].closed_observed_ms))
        self.assertEqual(summarize(tied)[3], 750)
        self.assertEqual(recovery_clock(tied), (0, None, (0,)))
        self.assertTrue(episodes(self.c, replace(self.a, fills=fills[:-1]))[1])


class PostLossShadowTests(unittest.TestCase):
    def setUp(self):
        test = wave28.EconomicShadowTests()
        test.setUp()
        self.addCleanup(test.doCleanups)
        self.f, self.w, self.ec = test.f, test.w, test.claim
        f = self.f
        values = (stable_hash(f.c), HEX, f.v.audit_sha256, f.v.comparison_sha256,
                  self.w.report_sha256, HEX, f.v.intent_sha256, 120, 124, (), HEX,
                  0, 0, 0, 0, 0, 0, None, (), 0, None, None, 10, 10000, 10,
                  1000, (), "POST_LOSS_PAPER_REVIEW_READY")
        self.recovery = Report(*values, stable_hash(("apex-post-loss-review-v1", values)))
        self.claim = sign(f.r, "apex-post-loss-shadow-review", 121,
                          stable_hash((self.recovery, self.w, f.d, f.v, f.e)))

    def submit(self, clock):
        f = self.f
        return consume_recovery(f.path, f.c, f.approval, f.r[1], f.o[1], f.cp, f.pc,
                                f.d, f.v, self.w, self.recovery, self.claim, self.ec,
                                f.rc, f.e, f.ec, clock)

    def test_shorter_post_loss_expiry_rolls_back(self):
        times = iter((123, 123, 124))
        with self.assertRaises(ValueError):
            self.submit(lambda: next(times))
        self.assertEqual(self.f.current().sequence, 0)
        receipt = self.submit(lambda: 123)
        self.assertFalse(receipt.authorizes_orders)
        self.assertEqual(self.f.current().sequence, 1)



class AutopsyTests(unittest.TestCase):
    def test_reconciled_loss_queue_is_not_causal_attribution(self):
        class LossFixture(wave25.OutcomeTests):
            def round_trip(self, intent, qty, start):
                for leg, offset, price in (("ENTRY", 0, 1000), ("EXIT", 3, 999)):
                    name = intent+leg
                    self.event(intent, "RESERVE", name, start+offset, qty, leg)
                    self.event(intent, "ACK", name, start+offset+1, qty, leg, venue_order=name)
                    self.event(intent, "FILL", name, start+offset+2, qty, leg, venue_order=name,
                               fill_id=name+"fill", executed_ms=start+offset+2,
                               price_ticks=price, fee_cents=qty*50)

        f = LossFixture()
        f.setUp()
        self.addCleanup(f.doCleanups)
        result = autopsy(f.c, f.report(), 100)
        self.assertEqual([r.paper_net_cents for r in result.loss_rows], [-750, -1500])
        self.assertEqual(result.unresolved_intents, ("i4",))
        self.assertIn("UNRESOLVED_OUTCOMES", result.blockers)
        self.assertFalse(result.establishes_causal_attribution)
        self.assertFalse(result.authorizes_orders)
        self.assertTrue(any(w.task == "REVIEW_DECISION_OR_RESERVATION_CHRONOLOGY"
                            for w in result.queue))


if __name__ == "__main__":
    unittest.main()
