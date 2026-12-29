from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign
from test_apex_wave6 import bridge, receipt_fixture
from test_apex_wave9 import roundtrip
from test_apex_wave11 import POLICIES, fixture

from scorpion.apex_acquisition import AcquisitionPolicy, InstrumentBinding, plan_acquisition
from scorpion.apex_campaign_dossier import Policy as DossierPolicy
from scorpion.apex_campaign_dossier import assess
from scorpion.apex_delay_decisions import Decision, Policy, evaluate
from scorpion.apex_evidence_frontier import quote_coverage, receipt_queue
from scorpion.apex_futures import Contract
from scorpion.apex_intraday_paper import BookMark, BrokerMark, MarkPolicy
from scorpion.apex_native import NS
from scorpion.apex_paper_bridge import join
from scorpion.apex_paper_evidence import AccountRule, Journal
from scorpion.apex_path_integrity import review
from scorpion.apex_provider_reconcile import Snapshot, compare
from scorpion.apex_runner_native import Session
from scorpion.apex_transfer import Rational
from scorpion.provenance import stable_hash


class ReviewTests(unittest.TestCase):
    def test_receipt_queue_never_admits(self):
        args = receipt_fixture()
        inv = args[0]
        empty = receipt_queue(inv)
        self.assertEqual(empty.groups, (("MISSING_SIGNED_BRIDGE", len(inv.candidates)),))
        result = receipt_queue(inv, bridge(args))
        self.assertEqual(result.proposed_review, 1)
        self.assertEqual(result.admitted, 0)
        self.assertEqual(sum(n for _, n in result.groups), len(inv.candidates))
        with self.assertRaises(ValueError):
            receipt_queue(inv, replace(bridge(args), rows=()))

    def test_peer_quote_geometry_is_not_delivery(self):
        plan, _, _, _, _, _, _, _ = fixture()
        plan = replace(plan, contracts=(*plan.contracts, Contract("ES", "ESH2027", 1, 300000000, 200),
                                        Contract("MES", "MESH2027", 1, 300000000, 50)))
        bindings = tuple(InstrumentBinding(c.symbol, i+1, c.start_ms, c.end_ms, HEX)
                         for i, c in enumerate(plan.contracts))
        policy = AcquisitionPolicy(("mbp-1",), 0, 0, 500, 100, 0, 0, 10, True)
        requests = plan_acquisition(plan, bindings, policy)
        result = quote_coverage(plan, bindings, policy, requests)
        self.assertEqual(result.complete_four_root, 2)
        self.assertFalse(result.authorizes_purchase)
        self.assertFalse(result.verifies_quote_delivery)
        narrow = replace(policy, peer_context=False)
        self.assertEqual(quote_coverage(plan, bindings, narrow,
                         plan_acquisition(plan, bindings, narrow)).complete_four_root, 0)
        with self.assertRaises(ValueError):
            quote_coverage(plan, bindings, policy, replace(requests, requests=()))

    def test_delay_cost_and_rejected_gains(self):
        plan, _, _, native, _, _, admitted, runner = fixture()
        checked = review(plan, admitted, native, POLICIES, "MICRO", runner)
        policy = Policy("base", (Session("first", 80*NS, 220*NS, ("call-1",)),
                                 Session("second", 1080*NS, 1220*NS, ("second",))),
                        (0, 100), 10000)
        decisions = tuple(Decision(s.identity, "REJECT" if i == 0 else "ALLOW",
                                   s.received_ms, HEX) for i, s in enumerate(plan.signals))
        cu = key("CUSTODIAN", "cu")
        ob = key("SOURCE_OBSERVER", "ob")
        rs = key("RESEARCHER", "rs")
        pin = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
        seal = sign(cu, "apex-delay-seal", 10, pin)

        def run(entries):
            dh = stable_hash((pin, entries))
            observation = sign(ob, "apex-delay-decisions", 2100, dh)
            proof = sign(rs, "apex-delay-review", 2200,
                         stable_hash((pin, runner.report_sha256, checked.report_sha256, dh)))
            return evaluate(plan, runner, checked, policy, entries, seal, cu[1],
                            observation, ob[1], proof, rs[1])

        result = run(decisions)
        cell, expensive = result.cells[:2]
        self.assertEqual(cell.net_vs_flat.lower, Rational(2000, 1))
        self.assertEqual(cell.net_vs_zero_delay.lower, Rational(0, 1))
        self.assertEqual(cell.rejected_foregone_gain_cents, 2000)
        self.assertEqual(cell.selective_vs_allow_all.lower, Rational(-1000, 1))
        self.assertEqual(expensive.net_vs_flat.lower, Rational(1000, 1))
        unknown = run((replace(decisions[0], action="UNKNOWN"), decisions[1])).cells[0]
        self.assertEqual(unknown.selective_vs_flat.known, 1)
        self.assertEqual(unknown.selective_vs_flat.lower, Rational(-4000, 1))
        self.assertFalse(result.verifies_decision_clock)
        with self.assertRaises(ValueError):
            run((replace(decisions[0], observed_ms=decisions[0].observed_ms+1), decisions[1]))
        with self.assertRaises(ValueError):
            run(decisions[:1])

    def test_campaign_dossier_refuses_incomplete_mark_window_and_stale_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            args, audit, _, _ = roundtrip(Path(d)/"journal")
        c, _, r, o = args
        md = key("MARKET_DATA_REVIEWER", "md")
        cu = key("CUSTODIAN", "cu")
        rule = AccountRule(c.account, c.venue, "PAPER", 1, 500, 10, 10000, True, HEX)
        journal = Journal(c.identity, c.account, c.venue, "PAPER", c.seal_sha256,
                          c.strategy_sha256, stable_hash(c.intents), 100, 220, 2, 0, 0, 0, 0,
                          1000, HEX)
        jc = sign(o, "apex-paper-execution-export", 230, stable_hash((journal, audit.fills)))
        rc = sign(r, "apex-paper-account-rules", 90, stable_hash(rule))
        ic = sign(r, "apex-paper-intent-roster", 90, stable_hash((
            c.identity, c.account, c.seal_sha256, c.strategy_sha256, c.intents)))
        mark_policy = MarkPolicy(100, 220, 60, 10, 10000, 0, 0, True)
        broker = (BrokerMark(100, 0, 0, 0, HEX), BrokerMark(150, -2000, 10, 0, HEX),
                  BrokerMark(205, 1000, 0, 0, HEX), BrokerMark(220, 1000, 0, 0, HEX))
        books = (BookMark(150, "MNQH2027", 149, 149, 998, 999, HEX),)
        scope = (stable_hash(c), audit.report_sha256, stable_hash(mark_policy))
        mc = sign(o, "apex-paper-broker-marks", 230, stable_hash((scope, broker)))
        qc = sign(md, "apex-paper-quote-marks", 230, stable_hash((scope, books)))
        integrated = join(c, audit, journal, audit.fills, jc, o[1], rule, rc, ic, r[1],
                          mark_policy, broker, books, mc, qc, md[1])
        snapshot = Snapshot(c.account, c.venue, "PAPER", stable_hash(c), audit.report_sha256,
                            HEX, 500, 100, (), (), audit.fills, True)
        ac = sign(r, "apex-provider-audit-review", 215, audit.report_sha256)
        sc = sign(o, "apex-provider-snapshot", 505, stable_hash(snapshot))
        comparison = compare(c, audit, snapshot, sc, o[1], ac, r[1], 510, 20)
        policy = DossierPolicy(1, 4, 100, 20)
        seal = sign(cu, "apex-campaign-dossier-seal", 90,
                    stable_hash((stable_hash(c), stable_hash(policy))))
        proof = sign(r, "apex-campaign-dossier-review", 515,
                     stable_hash((stable_hash(c), stable_hash(policy), audit.report_sha256,
                                  integrated.report_sha256, comparison.report_sha256)))
        result = assess(c, audit, integrated, comparison, snapshot, policy, seal, cu[1],
                        proof, r[1], 550)
        self.assertIn("INSUFFICIENT_CAMPAIGN_MARK_COVERAGE", result.blockers)
        self.assertIn("STALE_DOSSIER_COMPARISON", result.blockers)
        self.assertEqual(result.completed_intents, 1)
        self.assertFalse(result.authorizes_live_activation)
        with self.assertRaises(ValueError):
            assess(c, audit, integrated, replace(comparison, blockers=("X",)), snapshot, policy,
                   seal, cu[1], proof, r[1], 550)
