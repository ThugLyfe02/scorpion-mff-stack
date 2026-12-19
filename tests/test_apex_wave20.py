from __future__ import annotations

import json
import unittest
from dataclasses import replace

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import fixture

from scorpion.apex_decision_accountability import ABSTAIN, READY, Decision, Outcome, Protocol, account
from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_wave20_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class AccountabilityTests(unittest.TestCase):
    def setUp(self):
        c, _, r, _ = fixture()
        first = c.intents[0]
        self.c = replace(c, intents=(first, replace(first, identity="i2", signal="s2"),
                                    replace(first, identity="i3", signal="s3"),
                                    replace(first, identity="i4", signal="s4")))
        self.cu = key("CUSTODIAN", "cust")
        self.r = r
        self.md = key("MARKET_DATA_REVIEWER", "md")
        self.p = Protocol(stable_hash(self.c), HEX, 20, 1000, 600)
        self.seal = sign(self.cu, "apex-accountability-protocol", 99, stable_hash(self.p))

    def decision(self, index, blockers=()):
        i = self.c.intents[index]
        values = (stable_hash(self.c), stable_hash(i), HEX, HEX, HEX, HEX,
                  120, 140, 1, 20, 1, 100, blockers, ABSTAIN if blockers else READY)
        v = Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))
        return Decision(i.identity, v, sign(self.r, "apex-accountability-decision", 121,
                                          stable_hash((stable_hash(self.p), i.identity, v))))

    def outcome(self, index, net, start=121):
        i = self.c.intents[index]
        o = Outcome(i.identity, stable_hash(i), HEX, start, start+20, HEX, net)
        return o, sign(self.md, "apex-accountability-outcome", start+20,
                       stable_hash((stable_hash(self.p), o)))

    def run_report(self, decisions=(), outcomes=(), now=600):
        return account(self.c, self.p, self.seal, self.cu[1], decisions, self.r[1],
                       outcomes, self.md[1], now)

    def test_full_roster_missing_and_bounded(self):
        decisions = (self.decision(0), self.decision(1, ("STALE_SOURCE",)), self.decision(2))
        outcomes = (self.outcome(0, 9000), self.outcome(1, -600),
                    self.outcome(3, None, start=215))
        report = self.run_report(decisions, outcomes)
        self.assertEqual(len(report.rows), 4)
        self.assertEqual(report.omitted_decisions, 1)
        self.assertEqual(report.unresolved_outcomes, 2)
        ready, abstain, missing = report.buckets
        self.assertEqual((ready.observed, ready.lower_cents, ready.upper_cents), (1, 0, 2000))
        self.assertEqual((abstain.lower_cents, abstain.upper_cents), (-600, -600))
        self.assertEqual((missing.lower_cents, missing.upper_cents), (-1000, 1000))
        self.assertEqual(report.reason_counts, (("STALE_SOURCE", 1),))
        self.assertFalse(report.authorizes_orders)
        self.assertFalse(report.verifies_outcomes)
        keys = {x[1].key_id: x[1] for x in (self.cu, self.r, self.md)}
        data = dict(campaign=self.c, protocol=self.p, seal=self.seal, reviewer=self.r[1].key_id,
                    observer=self.md[1].key_id, decisions=decisions,
                    outcomes=[dict(outcome=o, claim=proof) for o, proof in outcomes])
        self.assertEqual(execute(json.loads(canonical_json(data)), keys, 600), report)

    def test_tamper_duplicate_and_wrong_timing(self):
        d = self.decision(0)
        o = self.outcome(0, 200)
        for decisions, outcomes in (
            ((d, d), ()), ((d,), (o, o)),
            ((replace(d, verdict=replace(d.verdict, authorizes_orders=True)),), ()),
            ((replace(d, verdict=replace(d.verdict, spread_ticks=3)),), ()),
            ((d,), (self.outcome(0, 200, start=120),)),
            ((), (o,)),
            ((d,), ((replace(o[0], net_cents=999), o[1]),)),
        ):
            with self.subTest(decisions=decisions, outcomes=outcomes), self.assertRaises(ValueError):
                self.run_report(decisions, outcomes)
        with self.assertRaises(ValueError):
            self.run_report(now=599)

    def test_expired_ready_and_distinct_roles(self):
        d = self.decision(0)
        late = replace(d, claim=sign(self.r, "apex-accountability-decision", 140,
                                     d.claim.payload_sha256))
        with self.assertRaises(ValueError):
            self.run_report((late,))
        with self.assertRaises(ValueError):
            account(self.c, self.p, self.seal, self.cu[1], (), self.r[1], (), self.r[1], 600)
