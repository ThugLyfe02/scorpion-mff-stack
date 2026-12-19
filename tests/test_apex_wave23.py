from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave22 as wave22
from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import fixture

from scorpion.apex_entry_verdict import Evidence, Policy, Portfolio, Qualification, Source, Verdict
from scorpion.apex_futures import Quote, Signal
from scorpion.apex_native import NativePolicy
from scorpion.apex_native_decision_audit import CalibrationProtocol, Model
from scorpion.apex_paper_lifecycle import GENESIS, Checkpoint, audit, initialize
from scorpion.apex_portfolio_guard import AccountLimit, AccountState, Exposure, GuardPolicy, Shock
from scorpion.apex_provider_reconcile import Snapshot
from scorpion.apex_replication_audit import Report, Row
from scorpion.apex_review_coordinator import ReviewPolicy, coordinate
from scorpion.apex_transfer import Rational
from scorpion.apex_wave23_cli import execute
from scorpion.provenance import canonical_json, stable_hash


def make_report(rows, **changes):
    fields = dict(challenge_sha256=HEX, primary_calibration_sha256=HEX,
                  secondary_calibration_sha256=HEX, rows=rows, cohorts=(),
                  duplicate_records=False, shared_export_hashes=(), mismatched_cells=0,
                  unavailable_cells=0, unstable_labels=0,
                  leave_one_component_out_upper=Rational(-1, 5),
                  late_minus_early_lower=Rational(0, 1), late_minus_early_upper=Rational(0, 1),
                  findings=())
    fields.update(changes)
    values = tuple(fields.values())
    return Report(**fields, report_sha256=stable_hash(("apex-replication-audit-v1", values)))


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        c, _, _, _ = fixture()
        i = c.intents[0]
        old = (i, replace(i, identity="i2", signal="s2", created_ms=300, expires_ms=400))
        self.h = replace(c, intents=old)
        self.c = replace(c, identity="new", starts_ms=650, expires_ms=850,
                         intents=(replace(i, identity="new", signal="new_signal",
                                          created_ms=660, expires_ms=800),))
        self.cp = CalibrationProtocol(stable_hash(self.h), HEX,
                                      Model(NativePolicy(0, 1, 1, 1), 1),
                                      10, 20, 5000, 600)
        self.policy = ReviewPolicy(HEX, HEX, HEX, 1000, 2, 2, 2, 0)
        self.cu = key("CUSTODIAN", "cust")
        self.seal = sign(self.cu, "apex-paper-review-policy", 99, stable_hash(self.policy))
        self.rows = tuple(Row(i.identity, i.root, i.side, epoch, "NARROW", n, 8000,
                              (), 1, -21000000, -21000000)
                          for i, epoch, n in zip(old, ("EARLY", "LATE"), (1, 2), strict=True))

    def verdict(self, blockers=(), expires=690):
        values = (stable_hash(self.c), stable_hash(self.c.intents[0]), HEX, HEX, HEX, HEX,
                  670, expires, 1, 20, 1, 100, blockers,
                  "ABSTAIN" if blockers else "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        return Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))

    def run_review(self, report=None, verdict=None, policy=None, seal=None):
        r = report or make_report(self.rows)
        q = Qualification(HEX, HEX, r.report_sha256, 800, "PAPER_REVIEW_QUALIFIED")
        return coordinate(self.c, "new", q, verdict or self.verdict(), self.h, self.cp, r,
                          policy or self.policy, seal or self.seal, self.cu[1], 655, 670)

    def test_ready_refresh_and_abstain(self):
        r = self.run_review()
        self.assertEqual(r.disposition, "PAPER_CANDIDATE_FOR_HUMAN_REVIEW")
        self.assertEqual(r.matched_root_side_intents, 2)
        self.assertEqual(r.expires_ms, 690)
        self.assertFalse(r.authorizes_orders)
        self.assertFalse(r.establishes_expected_profit)
        r = self.run_review(verdict=self.verdict(("QUOTE_NOT_CURRENT",), expires=669))
        self.assertEqual(r.disposition, "REFRESH_EVIDENCE")
        r = self.run_review(verdict=self.verdict(("SOURCE_NOT_ACTIVE",)))
        self.assertEqual(r.disposition, "ABSTAIN")
        r = self.run_review(verdict=self.verdict(expires=669))
        self.assertEqual(r.disposition, "ABSTAIN")

    def test_history_rejection(self):
        r = self.run_review(report=make_report(self.rows, duplicate_records=True,
                                               unavailable_cells=1))
        self.assertEqual(r.disposition, "ABSTAIN")
        self.assertIn("SHARED_CAPTURE_PROVENANCE", r.research_blockers)
        self.assertIn("REPLICATION_OR_STRESS_UNRESOLVED", r.research_blockers)
        r = self.run_review(report=make_report(self.rows, late_minus_early_upper=Rational(1, 5)))
        self.assertIn("POSSIBLE_TEMPORAL_SCORE_DEGRADATION", r.research_blockers)
        r = self.run_review(report=make_report(tuple(replace(row, excess_upper=0)
                                                    for row in self.rows)))
        self.assertIn("MATCHED_FORECAST_SCORE_NOT_BELOW_LIMIT", r.research_blockers)

    def test_report_and_policy_hash_integrity(self):
        with self.assertRaises(ValueError):
            self.run_review(report=replace(make_report(self.rows), duplicate_records=True))
        with self.assertRaises(ValueError):
            self.run_review(policy=replace(self.policy, min_intents=3))
        with self.assertRaises(ValueError):
            self.run_review(verdict=replace(self.verdict(), authorizes_orders=True))
        with self.assertRaises(ValueError):
            self.run_review(report=make_report(self.rows[:1]))
        late = sign(self.cu, "apex-paper-review-policy", 100, stable_hash(self.policy))
        with self.assertRaises(ValueError):
            self.run_review(seal=late)

    def test_cli_recomputes_both_sources(self):
        hist = wave22.ReplicationTests()
        hist.setUp()
        f = hist.f
        report = hist.run_report()
        c = self.c
        i = c.intents[0]
        account, observer = key("ACCOUNT_REVIEWER", "account"), key("PAPER_OBSERVER", "paper")
        src = key("SOURCE_OBSERVER", "src")
        approval = sign(account, "apex-paper-campaign", 640, stable_hash(c))
        policy = Policy(50, 20, 10, 10, 2, 3, 3000)
        q = Qualification(HEX, HEX, report.report_sha256, 800, "PAPER_REVIEW_QUALIFIED")
        source = Source(Signal(i.signal, "QQQ", 1, "DIRECTIONAL", 651, 655),
                        HEX, 670, "ACTIVE")
        quote = Quote(i.symbol, 674, 675, 1000, 1001, 20, 20)
        limit = AccountLimit(c.account, c.venue, "PAPER", HEX, 1, 850, 20, 10000, 100)
        risk = GuardPolicy(10, 0, 20, 20, 10000, 1)
        shocks = tuple(Shock(n, x, y) for n, x, y in
                       (("a", -5, -5), ("b", 5, 5), ("c", -5, 5), ("d", 5, -5)))
        prop = Exposure(i.identity, c.account, i.symbol, i.root, i.side, i.quantity, "PROPOSED")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"journal"
            initialize(path, c, approval, account[1], observer[1])
            cp = Checkpoint(stable_hash(c), 0, GENESIS)
            pc = sign(observer, "apex-paper-order-checkpoint", 668, stable_hash(cp))
            a = audit(path, c, approval, account[1], observer[1], cp, pc)
            snap = Snapshot(c.account, c.venue, "PAPER", stable_hash(c), a.report_sha256,
                            HEX, 673, c.starts_ms, (), (), (), True)
            state = AccountState(c.account, 673, 10000, 0, 0, HEX, True)
            p = Portfolio(limit, state, (), prop, shocks, risk)
            rh = stable_hash(((limit,), c.contracts, shocks, risk))
            sh = stable_hash(((state,), ()))
            e = Evidence(
                sign(f.cu, "apex-entry-policy", 640, stable_hash((HEX, policy))),
                sign(f.rs, "apex-entry-qualification", 640, stable_hash(q)),
                sign(src, "apex-entry-source", 670, stable_hash((stable_hash(c), i, source))),
                sign(f.md, "apex-entry-quote", 675, stable_hash((stable_hash(c), i, quote))),
                sign(observer, "apex-provider-snapshot", 673, stable_hash(snap)),
                sign(account, "apex-provider-audit-review", 672, a.report_sha256),
                sign(account, "apex-portfolio-rules", 640, rh),
                sign(observer, "apex-portfolio-state", 673, sh),
                sign(f.rs, "apex-portfolio-proposal", 676, stable_hash((rh, sh, (prop,)))))
            history = dict(campaign=f.c, calibration=f.cp, calibration_seal=f.seal,
                           challenge=hist.policy, challenge_seal=hist.seal,
                           forecaster=f.rs[1].key_id,
                           forecasts=[dict(forecast=v, claim=cl) for v, cl in hist.forecasts],
                           primary=f.capture, secondary=hist.second())
            current = dict(journal_audit=dict(campaign=c, approval=approval,
                                             observer_key=observer[1].key_id,
                                             checkpoint=cp, checkpoint_claim=pc),
                           intent_id=i.identity, snapshot=snap, source=source, quote=quote,
                           qualification=q, portfolio=p, policy=policy, evidence=e)
            review_policy = replace(self.policy, challenge_sha256=stable_hash(hist.policy))
            seal = sign(f.cu, "apex-paper-review-policy", 99, stable_hash(review_policy))
            data = dict(historical=history, current=current, review_policy=review_policy,
                        review_policy_seal=seal)
            keys = {k[1].key_id: k[1] for k in
                    (f.cu, f.rs, f.md, f.ob, account, observer, src)}
            result = execute(json.loads(canonical_json(data)), keys, path, 677)
            self.assertEqual(result.disposition, "ABSTAIN")
            self.assertIn("SHARED_CAPTURE_PROVENANCE", result.research_blockers)
            self.assertEqual(result.current_blockers, ())
            self.assertEqual(result.research_sha256, report.report_sha256)
            self.assertEqual(audit(path, c, approval, account[1], observer[1], cp, pc), a)
