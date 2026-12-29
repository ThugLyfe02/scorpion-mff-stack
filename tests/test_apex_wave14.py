from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from test_apex_frontier import fixture
from test_apex_wave5 import HEX, key, sign
from test_apex_wave6 import snowflake
from test_apex_wave9 import fixture as paper_fixture

from scorpion.apex_execution_gap import GapCell, GapReport
from scorpion.apex_experiment_ledger import Checkpoint, Experiment, SignedExperiment, require_fresh
from scorpion.apex_experiment_ledger import review as experiments_review
from scorpion.apex_forward_receipts import GENESIS, Batch, Observation, Scope, SignedBatch
from scorpion.apex_gap_calibration import Evidence, Policy, evaluate
from scorpion.apex_native import NS
from scorpion.apex_native_seal import Cohort, NativeSeal
from scorpion.apex_receipt_spool import append, export, head, initialize
from scorpion.apex_runner_native import Session
from scorpion.provenance import stable_hash


class SpoolTests(unittest.TestCase):
    def test_conflicting_append_and_external_rollback_detection(self):
        start = 1_800_000_000_000
        channel = snowflake(start-100)
        scope = Scope("scope", "collector", (channel,), start, start+100, 5)
        ob, cu = key("SOURCE_OBSERVER", "ob"), key("CUSTODIAN", "cu")
        e = Observation(1, "CREATE", channel, snowflake(start), start+10, 1, HEX, HEX)
        batch = Batch(stable_hash(scope), GENESIS, 1, start, start+100, False, (e,))

        def signed(b):
            return SignedBatch(b, sign(ob, "apex-forward-batch", start+101, stable_hash(b)))

        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"spool.sqlite"
            initialize(path, scope, ob[1])

            def attempt(b):
                try:
                    append(path, scope, ob[1], signed(b))
                    return True
                except ValueError:
                    return False

            other = replace(batch, events=(replace(e, content_sha256="b"*64),))
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(attempt, (batch, other)))
            self.assertEqual(sum(outcomes), 1)
            latest = head(path, scope, ob[1])
            cp = latest.checkpoint()
            claim = sign(cu, "apex-forward-checkpoint", start+110, stable_hash(cp))
            self.assertEqual(len(export(path, scope, ob[1], cp, claim, cu[1]).receipts), 1)
            with closing(sqlite3.connect(path)) as db:
                db.execute("DELETE FROM batches")
                db.commit()
            with self.assertRaises(ValueError):
                export(path, scope, ob[1], cp, claim, cu[1])


class ExposureTests(unittest.TestCase):
    def test_fresh_vs_renamed_holdout_and_blocked_consumption(self):
        plan, _, _ = fixture()
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        train = plan
        first_train = (Session("train", 80*NS, 220*NS, ("call-1",)),)

        def experiment(name, ident, when, prior, order, signed_ms, capture):
            holdout = replace(plan, signals=(replace(plan.signals[0], identity=ident,
                                                     event_ms=when, received_ms=when+10),))
            hs = (Session("hold", (when-10)*NS, (when+120)*NS, (ident,)),)
            seal = NativeSeal(name, HEX, HEX, 250*NS, 20*NS,
                              Cohort(stable_hash(train), HEX, stable_hash(first_train)),
                              Cohort(stable_hash(holdout), capture, stable_hash(hs)),
                              ("call-1",), (ident,), ())
            x = Experiment(seal, train, holdout, first_train, hs, prior, order)
            sc = sign(cu, "apex-native-seal", signed_ms, stable_hash(seal))
            return SignedExperiment(x, sc, sign(rs, "apex-experiment-disclosure", signed_ms+1,
                                               stable_hash((x, sc))))

        one = experiment("one", "held", 300, GENESIS, 1, 50, "b"*64)
        two = experiment("two", "alias", 300, stable_hash(one), 2, 60, "c"*64)
        three = experiment("three", "new", 600, stable_hash(two), 3, 450, "d"*64)
        entries = (one, two, three)
        cp = Checkpoint(3, stable_hash(three))
        proof = sign(cu, "apex-experiment-checkpoint", 800, stable_hash(cp))
        result = experiments_review(entries, cp, proof, cu[1], rs[1], 800)
        self.assertEqual(result.entries[0].blockers, ())
        self.assertIn("HOLDOUT_NOT_FRESH_AFTER_PRIOR_EXPOSURE", result.entries[1].blockers)
        self.assertEqual(result.entries[2].blockers, ())
        self.assertEqual(result.status, "BLOCKED")
        require_fresh(result, three.experiment.seal)
        with self.assertRaises(ValueError):
            require_fresh(result, two.experiment.seal)
        with self.assertRaises(ValueError):
            experiments_review(entries[:2], cp, proof, cu[1], rs[1], 800)


class GapCalibrationTests(unittest.TestCase):
    def test_missingness_and_leave_campaign_out(self):
        a, _, _, _ = paper_fixture()
        i = replace(a.intents[0], identity="i2", signal="s2", created_ms=610, expires_ms=715)
        b = replace(a, identity="second", starts_ms=600, expires_ms=900, intents=(i,))
        c, o = key("CUSTODIAN", "c"), key("PAPER_OBSERVER", "o")
        policy = Policy(500, 10000, 2, 2)
        family = stable_hash(((stable_hash(a), stable_hash(b)), policy))
        seal = sign(c, "apex-gap-calibration-seal", 90, family)

        def evidence(campaign, cell):
            matched = int(cell.state == "MATCHED")
            values = (HEX, (cell,), matched, cell.paper_minus_model_cents,
                      "COMPLETE" if matched else "UNKNOWN_CELLS")
            gap = GapReport(*values, stable_hash(("apex-execution-gap-v1", values)))
            return Evidence(campaign, gap, sign(o, "apex-gap-calibration-observation", 1000,
                            stable_hash((family, stable_hash(campaign), gap.report_sha256))))

        first = evidence(a, GapCell("i", "s", 2000, 1000, -1000, "MATCHED"))
        second = evidence(b, GapCell("i2", "s2", None, None, None, "UNKNOWN"))
        result = evaluate((a, b), policy, (first, second), seal, c[1], o[1])
        root = result.roots[0]
        self.assertEqual((root.adverse_quantile_lower_cents, root.adverse_quantile_upper_cents),
                         (100, 500))
        self.assertEqual(root.max_leave_campaign_upper_cents, 500)
        self.assertIn("UNKNOWN_GAPS", root.blockers)
        self.assertFalse(result.authorizes_parameter_changes)
        with self.assertRaises(ValueError):
            evaluate((a, b), policy, (first,), seal, c[1], o[1])
