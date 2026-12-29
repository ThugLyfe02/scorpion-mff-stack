from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave21 as wave21
from test_apex_wave5 import HEX, key, sign

from scorpion.apex_decision_accountability import Decision, Protocol
from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_outcome_accountability import Policy, evaluate
from scorpion.apex_paper_lifecycle import GENESIS, Checkpoint, Event, append, audit, initialize
from scorpion.apex_provider_reconcile import Snapshot, Working
from scorpion.apex_wave25_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        f = wave21.NativeDecisionTests()
        f.setUp()
        self.f = f
        i = f.c.intents[0]
        self.c = replace(f.c, intents=tuple(replace(i, identity=f"i{n}", signal=f"s{n}")
                                          for n in range(5)))
        self.r, self.o = key("ACCOUNT_REVIEWER", "account"), key("PAPER_OBSERVER", "paper")
        self.approval = sign(self.r, "apex-paper-campaign", 90, stable_hash(self.c))
        self.protocol = Protocol(stable_hash(self.c), f.model.pin, 20, 10000, 600)
        self.ps = sign(f.cu, "apex-accountability-protocol", 99, stable_hash(self.protocol))
        self.policy = Policy(stable_hash(self.protocol), 10, 10000)
        self.seal = sign(f.cu, "apex-outcome-accountability-policy", 99, stable_hash(self.policy))
        intent = self.c.intents[0]
        values = (stable_hash(self.c), stable_hash(intent), HEX, HEX, HEX, HEX,
                  119, 140, 1, 20, 1, 100, (), "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        v = Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))
        self.decision = Decision(intent.identity, v, sign(
            self.r, "apex-accountability-decision", 120,
            stable_hash((stable_hash(self.protocol), intent.identity, v))))
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name)/"journal"
        initialize(self.path, self.c, self.approval, self.r[1], self.o[1])
        self.a = None
        self.round_trip("i0", 5, 121)
        self.event("i1", "RESERVE", "rej", 130, 10)
        self.event("i1", "REJECTED", "rej", 131, 10)
        self.round_trip("i3", 10, 140)
        self.event("i4", "RESERVE", "working", 150, 2)
        self.event("i4", "ACK", "working", 151, 2, venue_order="w")
        self.cp = Checkpoint(stable_hash(self.c), self.a.sequence, self.a.head_sha256)
        self.pc = sign(self.o, "apex-paper-order-checkpoint", 505, stable_hash(self.cp))
        self.a = audit(self.path, self.c, self.approval, self.r[1], self.o[1], self.cp, self.pc)
        self.snap = Snapshot(self.c.account, self.c.venue, "PAPER", stable_hash(self.c),
                             self.a.report_sha256, HEX, 510, self.c.starts_ms, (),
                             (Working("w", i.symbol, 1, 2),), self.a.fills, True)
        self.ac = sign(self.r, "apex-provider-audit-review", 506, self.a.report_sha256)
        self.sc = sign(self.o, "apex-provider-snapshot", 511, stable_hash(self.snap))

    def event(self, intent, kind, order, ms, qty, leg="ENTRY", **kw):
        a = self.a
        e = Event(stable_hash(self.c), a.sequence+1 if a else 1,
                  a.head_sha256 if a else GENESIS, kind, order, intent, leg, qty, ms, **kw)
        proof = sign(self.r if kind == "RESERVE" else self.o,
                     "apex-paper-order-event", ms, stable_hash(e))
        self.a = append(self.path, self.c, self.approval, self.r[1], self.o[1], e, proof, ms)

    def round_trip(self, intent, qty, start):
        for leg, offset, price in (("ENTRY", 0, 1000), ("EXIT", 3, 1004)):
            name = intent+leg
            self.event(intent, "RESERVE", name, start+offset, qty, leg)
            self.event(intent, "ACK", name, start+offset+1, qty, leg, venue_order=name)
            self.event(intent, "FILL", name, start+offset+2, qty, leg, venue_order=name,
                       fill_id=name+"fill", executed_ms=start+offset+2,
                       price_ticks=price, fee_cents=qty*50)

    def report(self, snap=None, proof=None):
        f = self.f
        return evaluate(self.c, self.protocol, self.ps, self.policy, self.seal, f.cu[1],
                        (self.decision,), self.r[1], self.o[1], self.a, snap or self.snap,
                        proof or self.sc, self.ac, f.capture, f.md[1], f.model, 600)

    def test_complete_roster_and_partial_reconciliation(self):
        r = self.report()
        self.assertEqual([x.state for x in r.rows],
                         ["PARTIAL_ROUND_TRIP", "REJECTED_NO_FILL", "UNATTEMPTED",
                          "FULL_ROUND_TRIP", "UNRESOLVED"])
        self.assertEqual([x.declared_paper_net_cents for x in r.rows],
                         [500, 0, 0, 1000, None])
        self.assertEqual(len(r.rows), 5)
        self.assertEqual(r.rows[0].reservation_timing_state, "WITHIN_RECORDED_REVIEW_WINDOW")
        self.assertEqual(r.rows[1].reservation_timing_state, "NO_RECORDED_READY_REVIEW")
        self.assertIsNotNone(r.rows[0].first_entry_clock_gap_ns)
        self.assertFalse(r.authorizes_orders)
        self.assertIn("RECONCILE_ENTRIES_WITHOUT_RECORDED_READY_REVIEW", r.findings)
        self.assertIn("INVESTIGATE_PARTIAL_QUANTITY_DISCREPANCIES", r.findings)
        total = next(c for c in r.cohorts if c.name == "ALL")
        self.assertEqual(total.known_paper_net, 4)
        self.assertGreaterEqual(total.clipped_gap_upper_cents-total.clipped_gap_lower_cents, 20000)

    def test_incomplete_snapshot_never_zero(self):
        snap = replace(self.snap, complete=False)
        proof = sign(self.o, "apex-provider-snapshot", 511, stable_hash(snap))
        r = self.report(snap, proof)
        self.assertTrue(all(x.declared_paper_net_cents is None for x in r.rows))
        self.assertIn("RECONCILE_ACCOUNT_SNAPSHOT", r.findings)
        with self.assertRaises(ValueError):
            self.report(snap, self.sc)

    def test_cli_reads_journal(self):
        f = self.f
        keys = {k[1].key_id: k[1] for k in (f.cu, f.md, self.r, self.o)}
        data = dict(journal_audit=dict(campaign=self.c, approval=self.approval,
                                       observer_key=self.o[1].key_id, checkpoint=self.cp,
                                       checkpoint_claim=self.pc),
                    protocol=self.protocol, protocol_seal=self.ps, policy=self.policy,
                    policy_seal=self.seal, decisions=(self.decision,), snapshot=self.snap,
                    snapshot_claim=self.sc, audit_claim=self.ac, capture=f.capture, model=f.model)
        self.assertEqual(execute(json.loads(canonical_json(data)), keys, self.path, 600),
                         self.report())
