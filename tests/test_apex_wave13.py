from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign
from test_apex_wave6 import bridge, receipt_fixture, snowflake
from test_apex_wave9 import fixture as paper_fixture

from scorpion.apex_acquisition import AcquisitionPolicy, Estimate, InstrumentBinding
from scorpion.apex_batch_acquisition import BatchEstimate, aggregate, prepare
from scorpion.apex_forward_receipts import (
    GENESIS,
    Batch,
    Checkpoint,
    Observation,
    Scope,
    SignedBatch,
)
from scorpion.apex_forward_receipts import review as capture_review
from scorpion.apex_futures import Contract, Plan, Signal
from scorpion.apex_paper_evidence import AccountRule
from scorpion.apex_paper_lifecycle import Checkpoint as PaperCheckpoint
from scorpion.apex_paper_lifecycle import audit, initialize
from scorpion.apex_paper_preflight import Policy
from scorpion.apex_paper_preflight import review as preflight
from scorpion.apex_provider_reconcile import Position, Snapshot
from scorpion.apex_receipt_bridge import Link
from scorpion.apex_roster import Disposition
from scorpion.provenance import stable_hash


class ForwardTests(unittest.TestCase):
    def test_checkpoint_gap_revision_and_fork(self):
        start = 1_800_000_000_000
        channel = snowflake(start-100)
        scope = Scope("forward", "collector", (channel,), start, start+100, 5)
        ob, cu = key("SOURCE_OBSERVER", "ob"), key("CUSTODIAN", "cu")
        e = Observation(1, "CREATE", channel, snowflake(start), start+10, 2, HEX, HEX)
        b = Batch(stable_hash(scope), GENESIS, 1, start, start+100, False, (e,))

        def run(batch):
            signed = SignedBatch(batch, sign(ob, "apex-forward-batch", start+101,
                                             stable_hash(batch)))
            cp = Checkpoint(stable_hash(scope), 1, stable_hash(signed),
                            batch.events[-1].sequence)
            claim = sign(cu, "apex-forward-checkpoint", start+102, stable_hash(cp))
            return capture_review(scope, (signed,), cp, claim, cu[1], ob[1])

        result = run(b)
        self.assertEqual(len(result.receipts), 1)
        self.assertFalse(result.verifies_clock_accuracy)
        self.assertFalse(result.authorizes_orders)
        gap = run(replace(b, events=(replace(e, sequence=2),)))
        self.assertIn("CAPTURE_SEQUENCE_GAP", gap.blockers)
        self.assertEqual(gap.receipts, ())
        revision = replace(e, sequence=2, kind="EDIT", received_ms=start+20)
        self.assertEqual(run(replace(b, events=(e, revision))).receipts, ())
        with self.assertRaises(ValueError):
            run(replace(b, previous_sha256=HEX))


class BatchTests(unittest.TestCase):
    def test_receipt_binding_and_global_budget(self):
        inv, messages, receipts, channels, links, receipt_policy, when = receipt_fixture()
        second_message = replace(messages[0], message_id=snowflake(when, 2))
        second_receipt = replace(receipts[0], message_id=second_message.message_id, sequence=2)
        second_link = Link(inv.candidates[0].identity, second_message.message_id, HEX)
        corroborated = bridge((inv, (*messages, second_message), (*receipts, second_receipt),
                               channels, (*links, second_link), receipt_policy, when))
        proposals = {d.row: d for d in corroborated.proposed_inclusions}
        decisions = tuple(proposals[r.identity] if r.identity in proposals else
                          Disposition(r.identity, "EXCLUDE", None, None, None, None, HEX, "OTHER")
                          for r in inv.candidates)
        source = key("SOURCE_REVIEWER", "roster")
        claim = sign(source, "apex-roster-review", when+1000,
                     stable_hash((inv.report_sha256, tuple(sorted(decisions, key=lambda d: d.row)))))
        signals = []
        for row in inv.candidates:
            if row.identity in proposals:
                d = proposals[row.identity]
                signals.append(Signal(d.message_id, row.ticker, row.side, "DIRECTIONAL",
                                      d.event_ms, d.received_ms))
        signals.sort(key=lambda s: (s.received_ms, s.identity))
        contracts = tuple(Contract(root, root+"H2027", when-1000, when+10000, 50)
                          for root in ("ES", "MES", "NQ", "MNQ"))
        plan = Plan(tuple(signals), contracts, (0, 20), (0, 1), 70, 20, 10, 20, 5, 5, 5)
        bindings = tuple(InstrumentBinding(c.symbol, i+1, c.start_ms, c.end_ms, HEX)
                         for i, c in enumerate(contracts))
        policy = AcquisitionPolicy(("mbp-1",), 10, 0, 1000, 128, 100, 1000, 100, True)
        pack = prepare(inv, decisions, corroborated, claim, source[1], plan, bindings, policy, 1)
        self.assertEqual(pack.complete_signals, 2)
        self.assertEqual(len(pack.batches), 2)
        self.assertTrue(all(len(b.acquisition.requests) == 4 for b in pack.batches))
        estimates = tuple(BatchEstimate(b.ordinal, tuple(
            Estimate(r.identity, when+1001, 20, 50, 10, HEX) for r in b.acquisition.requests))
                          for b in pack.batches)
        md = key("MARKET_DATA_REVIEWER", "md")
        proof = sign(md, "apex-batch-estimates", when+1002,
                     stable_hash((pack.report_sha256, estimates)))
        budget = aggregate(pack, policy, estimates, proof, md[1], when+1003)
        self.assertEqual(budget.blockers, ("AGGREGATE_COST_CAP",))
        self.assertFalse(budget.authorizes_purchase)
        with self.assertRaises(ValueError):
            prepare(inv, decisions, corroborated, claim, source[1],
                    replace(plan, signals=plan.signals[:1]), bindings, policy, 1)


class OpeningTests(unittest.TestCase):
    def test_opening_rejects_dirty_provider_and_risk_caps(self):
        c, campaign_claim, reviewer, observer = paper_fixture()
        custodian = key("CUSTODIAN", "cu")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"paper"
            initialize(path, c, campaign_claim, reviewer[1], observer[1])
            pt = PaperCheckpoint(stable_hash(c), 0, GENESIS)
            checkpoint = sign(observer, "apex-paper-order-checkpoint", 91, stable_hash(pt))
            audited = audit(path, c, campaign_claim, reviewer[1], observer[1], pt, checkpoint)
        snapshot = Snapshot(c.account, c.venue, "PAPER", stable_hash(c), audited.report_sha256,
                            HEX, 92, 50, (), (), (), True)
        rule = AccountRule(c.account, c.venue, "PAPER", 50, 600, 10, 10000, True, HEX)
        policy = Policy(20, 20, 10)

        def run(snap, rules=rule, now=95):
            obs = sign(observer, "apex-opening-provider-observation", 93, stable_hash(snap))
            rc = sign(reviewer, "apex-paper-account-rules", 90, stable_hash(rules))
            approval = sign(custodian, "apex-paper-opening-review", 94,
                            stable_hash((stable_hash(c), audited.report_sha256, stable_hash(snap),
                                         stable_hash(rules), stable_hash(policy), stable_hash(obs),
                                         stable_hash(rc))))
            return preflight(c, audited, snap, rules, policy, obs, observer[1], rc, reviewer[1],
                             approval, custodian[1], now_ms=now)

        result = run(snapshot)
        self.assertEqual(result.blockers, ())
        self.assertFalse(result.verifies_provider_authentication)
        self.assertIn("PROVIDER_NOT_FLAT_OR_HISTORY_INCOMPLETE",
                      run(replace(snapshot, positions=(Position("MNQH2027", 1),))).blockers)
        self.assertIn("POTENTIAL_CONTRACT_CAP_EXCEEDED",
                      run(snapshot, replace(rule, max_contracts=9)).blockers)
        with self.assertRaises(ValueError):
            run(snapshot, now=100)
