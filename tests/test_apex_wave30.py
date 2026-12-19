from __future__ import annotations

import json
import unittest
from dataclasses import fields, replace

import test_apex_wave29 as wave29
from test_apex_wave5 import HEX, key, sign

from scorpion import apex_loss_learning as learning
from scorpion import apex_loss_memory as memory
from scorpion.apex_loss_recovery import Episode
from scorpion.apex_paper_lifecycle import GENESIS, Checkpoint
from scorpion.apex_wave30_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        f = wave29.LossRecoveryTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        self.archive = f.path.with_name("memory")
        self.context = key("SOURCE_OBSERVER", "context")
        self.keys = dict(f.keys, **{self.context[1].key_id: self.context[1]})
        self.second = replace(f.c, identity="second", starts_ms=600, expires_ms=900,
                              intents=(replace(f.c.intents[0], identity="later", signal="later",
                                               created_ms=620, expires_ms=800),))
        self.p = memory.Policy(f.c.account, f.c.venue, (stable_hash(f.c), stable_hash(self.second)),
                               f.r[1].key_id, f.o[1].key_id, self.context[1].key_id,
                               10000, 10000, 1, 100, 2000, 10, (10000, 5000, 0))
        self.seal = sign(f.cu, "apex-loss-memory-policy", 95, stable_hash(self.p))
        self.common = {"policy": self.p, "seal": self.seal}
        self.call("init", self.common)
        cp = Checkpoint(stable_hash(f.c), f.a.sequence, f.a.head_sha256)
        snap = replace(f.s, observed_ms=510)
        ctx = memory.Context(f.c.intents[0].identity, stable_hash(f.c.intents[0]), "RANGE")
        self.prepare = dict(self.common, expected_head=GENESIS,
                            journal_audit={"campaign": f.c, "approval": f.approval,
                                           "observer_key": f.o[1].key_id, "checkpoint": cp,
                                           "checkpoint_claim": sign(f.o,
                                               "apex-paper-order-checkpoint", 225,
                                               stable_hash(cp))},
                            snapshot=snap, snapshot_claim=sign(f.o, "apex-provider-snapshot",
                                                              511, stable_hash(snap)),
                            audit_claim=sign(f.r, "apex-provider-audit-review", 506,
                                             f.a.report_sha256),
                            contexts=[{"context": ctx, "claim": sign(
                                self.context, "apex-loss-memory-context", 105,
                                stable_hash((stable_hash(self.p), stable_hash(f.c), ctx)))}])

    def call(self, mode, data):
        return execute(mode, json.loads(canonical_json(data)), self.keys,
                       self.archive, self.f.path, 550)

    def test_append_and_reset_veto(self):
        f = self.f
        rec = self.call("prepare", self.prepare)
        self.assertEqual(rec.rows[0].episode.net_cents, -1500)
        self.assertEqual(rec.rows[0].regime, "RANGE")
        ac = sign(f.r, "apex-loss-memory-record-account", 512, stable_hash(rec))
        oc = sign(f.o, "apex-loss-memory-record-observer", 513, stable_hash((rec, ac)))
        args = dict(self.prepare, account_claim=ac, observer_claim=oc)
        m = self.call("append", args)
        self.assertEqual(m.gross_loss_cents, 1500)
        self.assertEqual(m.quarantined_strategies, (f.c.strategy_sha256,))
        self.assertEqual(self.call("memory", dict(self.common, expected_head=m.head_sha256)), m)
        with self.assertRaises(ValueError):
            self.call("append", args)
        with self.assertRaises(ValueError):
            self.call("memory", dict(self.common, expected_head=GENESIS))
        # Direct unit test of the pure guard; the CLI recomputes the report from evidence.
        rr = replace(f.report(), campaign_sha256=stable_hash(self.second), episodes=(),
                     loss_count=0, proposed_micro=6, proposed_worst_stress_cents=1500,
                     evaluated_ms=650, expires_ms=660)
        values = tuple(getattr(rr, field.name) for field in fields(rr)
                       if field.name not in {"report_sha256", "authority", "authorizes_orders",
                                             "authorizes_live_activation",
                                             "establishes_intraday_loss_bound"})
        rr = replace(rr, report_sha256=stable_hash(("apex-post-loss-review-v1", values)))
        g = memory.guard(self.p, m, self.second, rr)
        self.assertEqual((g.gross_loss_cents, g.micro_ceiling, g.remaining_stress_cents),
                         (1500, 5, 1000))
        self.assertIn("STRATEGY_LOSS_QUARANTINE", g.blockers)
        self.assertIn("ACCOUNT_ROSTER_MICRO_CEILING", g.blockers)
        self.assertIn("ACCOUNT_ROSTER_LOSS_BUDGET", g.blockers)
        self.assertFalse(g.authorizes_orders)

    def test_bad_dual_signature_leaves_archive_at_genesis(self):
        f = self.f
        record = self.call("prepare", self.prepare)
        ac = sign(f.r, "apex-loss-memory-record-account", 512, stable_hash(record))
        bad = sign(f.o, "apex-loss-memory-record-observer", 513, HEX)
        with self.assertRaises(ValueError):
            self.call("append", dict(self.prepare, account_claim=ac, observer_claim=bad))
        self.assertEqual(self.call("memory", dict(self.common, expected_head=GENESIS)).records, ())
        with self.assertRaises(ValueError):
            replace(self.p, reduction_bps_by_loss=(10000, 10000, 0))

    def test_reject_late_context_and_snapshot(self):
        f = self.f
        ctx = self.prepare["contexts"][0]["context"]
        late = sign(self.context, "apex-loss-memory-context", 111,
                    stable_hash((stable_hash(self.p), stable_hash(f.c), ctx)))
        with self.assertRaises(ValueError):
            self.call("prepare", dict(self.prepare, contexts=[{"context": ctx, "claim": late}]))
        with self.assertRaises(ValueError):
            self.call("prepare", dict(self.prepare, snapshot=f.s, snapshot_claim=f.sc))
        unknown = self.call("prepare", dict(self.prepare, contexts=[]))
        self.assertEqual(unknown.rows[0].regime, "UNKNOWN")


class LearningTests(unittest.TestCase):
    def fixture(self, holdout_gain=False, unknown=False):
        cu = key("CUSTODIAN", "repair")
        rule = learning.Rule("pause", learning.Cohort(HEX, "MNQ", 1, "RANGE"), 1, 20)
        p = learning.Policy(HEX, 2, 4, (rule,), 2, 2, 100, 5000)
        seal = sign(cu, "apex-loss-repair-policy", 9, stable_hash(p))
        records = []
        for i in range(4):
            t = 100+i*100
            rows = []
            for j, (decision, pnl) in enumerate(((t+1, -100),
                                                 (t+12, 200 if holdout_gain and i >= 2 else -200),
                                                 (t+45, 150))):
                ep = Episode(f"i{j}", f"s{j}", "MNQ", f"a{i}{j}", f"b{i}{j}",
                             decision+5, 1, 1, pnl)
                rows.append(memory.Row(ep, HEX, HEX, 1, decision,
                                       "UNKNOWN" if unknown and i == 3 and j == 0 else "RANGE"))
            records.append(memory.Record(HEX, i+1, HEX, stable_hash(i), t, t+80, t+90,
                                         HEX, HEX, HEX, ("s0", "s1", "s2"), tuple(rows)))
        m = memory.Memory(HEX, HEX, 500, tuple(records), 0, 0, 0, (), HEX)
        return learning.propose(p, seal, cu[1], m)

    def test_holdout_and_unknown_regime(self):
        yes = self.fixture()
        self.assertEqual(yes.selected, "pause")
        self.assertIsNotNone(yes.holdout)
        self.assertEqual(yes.holdout.delta_cents, 400)
        self.assertFalse(yes.blockers)
        self.assertFalse(yes.authorizes_strategy_mutation)
        no = self.fixture(holdout_gain=True)
        self.assertEqual(no.selected, yes.selected)
        self.assertIn("NEGATIVE_CAMPAIGN_DELTA", no.blockers)
        self.assertIn("STRATEGY_LOSS_CONTEXT_UNKNOWN", self.fixture(unknown=True).blockers)


if __name__ == "__main__":
    unittest.main()
