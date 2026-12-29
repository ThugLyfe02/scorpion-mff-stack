from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign

from scorpion.apex_futures import Contract
from scorpion.apex_intraday_paper import BookMark, BrokerMark, MarkPolicy, reconcile
from scorpion.apex_paper_evidence import Intent
from scorpion.apex_paper_lifecycle import (
    GENESIS,
    Campaign,
    Checkpoint,
    Event,
    append,
    audit,
    initialize,
)
from scorpion.provenance import stable_hash


def fixture():
    c = Campaign("c", "account", "paper", "PAPER", HEX, HEX, 100, 500, 10,
                 (Contract("MNQ", "MNQH2027", 1, 1000, 50),),
                 (Intent("i", "s", "MNQ", "MNQH2027", 1, 10, 110, 215, 1000),))
    r, o = key("ACCOUNT_REVIEWER", "r"), key("PAPER_OBSERVER", "o")
    approval = sign(r, "apex-paper-campaign", 90, stable_hash(c))
    return c, approval, r, o


def event(c, prior, kind, order, ms, leg="ENTRY", quantity=10, venue=None, **fields):
    return Event(stable_hash(c), prior.sequence+1 if prior else 1,
                 prior.head_sha256 if prior else GENESIS, kind, order, "i", leg,
                 quantity, ms, venue, **fields)


def add(path, args, prior, kind, order, ms, leg="ENTRY", quantity=10, venue=None, **fields):
    c, approval, r, o = args
    e = event(c, prior, kind, order, ms, leg, quantity, venue, **fields)
    claim = sign(r if kind in ("RESERVE", "CANCEL_REQUEST") else o,
                 "apex-paper-order-event", ms, stable_hash(e))
    return append(path, c, approval, r[1], o[1], e, claim, ms)


def roundtrip(path):
    args = fixture()
    c, approval, r, o = args
    initialize(path, c, approval, r[1], o[1])
    a = add(path, args, None, "RESERVE", "entry", 120)
    a = add(path, args, a, "ACK", "entry", 130, venue="v1")
    a = add(path, args, a, "FILL", "entry", 140, quantity=10, venue="v1", fill_id="f1",
            executed_ms=139, price_ticks=1000, fee_cents=500)
    a = add(path, args, a, "RESERVE", "exit", 180, leg="EXIT")
    a = add(path, args, a, "ACK", "exit", 190, leg="EXIT", venue="v2")
    a = add(path, args, a, "FILL", "exit", 200, leg="EXIT", quantity=10, venue="v2",
            fill_id="f2", executed_ms=199, price_ticks=1004, fee_cents=500)
    point = Checkpoint(stable_hash(c), a.sequence, a.head_sha256)
    proof = sign(o, "apex-paper-order-checkpoint", 210, stable_hash(point))
    return args, audit(path, c, approval, r[1], o[1], point, proof), point, proof


class LifecycleTests(unittest.TestCase):
    def test_exact_replay_and_concurrent_reservation(self):
        c, approval, r, o = fixture()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            initialize(path, c, approval, r[1], o[1])
            e = event(c, None, "RESERVE", "entry", 120)
            claim = sign(r, "apex-paper-order-event", 120, stable_hash(e))
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: append(path, c, approval, r[1], o[1],
                                    e, claim, 120), range(4)))
            self.assertEqual(len({a.report_sha256 for a in results}), 1)
            self.assertEqual(results[0].reserved_entry_micro, 10)
            self.assertFalse(results[0].authorizes_orders)
            with self.assertRaises(ValueError):
                add(path, (c, approval, r, o), results[0], "RESERVE", "duplicate", 121)

    def test_partial_cancel_and_late_fill(self):
        args = fixture()
        c, approval, r, o = args
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            initialize(path, c, approval, r[1], o[1])
            a = add(path, args, None, "RESERVE", "entry", 120)
            a = add(path, args, a, "ACK", "entry", 130, venue="v1")
            a = add(path, args, a, "FILL", "entry", 140, quantity=3, venue="v1", fill_id="f1",
                    executed_ms=139, price_ticks=1000, fee_cents=150)
            self.assertEqual((a.open_micro, a.reserved_entry_micro), (3, 7))
            a = add(path, args, a, "CANCEL_REQUEST", "entry", 150, venue="v1")
            a = add(path, args, a, "FILL", "entry", 160, quantity=2, venue="v1", fill_id="f2",
                    executed_ms=159, price_ticks=1001, fee_cents=100)
            self.assertEqual((a.open_micro, a.reserved_entry_micro), (5, 5))
            a = add(path, args, a, "CANCELLED", "entry", 170, venue="v1")
            self.assertEqual((a.open_micro, a.reserved_entry_micro), (5, 0))
            with self.assertRaises(ValueError):
                add(path, args, a, "RESERVE", "exit", 180, leg="EXIT", quantity=6)

    def test_ambiguous_freeze_still_allows_reduce_only(self):
        args = fixture()
        c, approval, r, o = args
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            initialize(path, c, approval, r[1], o[1])
            a = add(path, args, None, "RESERVE", "entry", 120)
            a = add(path, args, a, "ACK", "entry", 130, venue="v")
            a = add(path, args, a, "FILL", "entry", 140, quantity=5, venue="v", fill_id="f1",
                    executed_ms=139, price_ticks=1000, fee_cents=250)
            a = add(path, args, a, "AMBIGUOUS", "entry", 150, venue="v")
            self.assertTrue(a.frozen)
            with self.assertRaises(ValueError):
                add(path, args, a, "RESERVE", "new", 160, quantity=1)
            a = add(path, args, a, "RESERVE", "exit", 160, leg="EXIT", quantity=5)
            self.assertTrue(a.frozen)
            self.assertEqual(a.peak_reserved_micro, 10)
            self.assertFalse(a.authorizes_orders)

    def test_reopen_checkpoint_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            args, result, point, proof = roundtrip(path)
            c, approval, r, o = args
            self.assertEqual(result.status, "LOCALLY_FLAT_REQUIRES_VENUE_RECONCILIATION")
            self.assertTrue(result.checkpoint_verified)
            self.assertEqual(len(result.fills), 2)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DELETE FROM events WHERE seq=6")
            with self.assertRaisesRegex(ValueError, "rollback"):
                audit(path, c, approval, r[1], o[1], point, proof)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE events SET digest=? WHERE seq=1", (HEX,))
            with self.assertRaisesRegex(ValueError, "tampering"):
                audit(path, c, approval, r[1], o[1])


def marks_fixture(path, drawdown=10000):
    args, result, _, _ = roundtrip(path)
    c, _, _, o = args
    data = key("MARKET_DATA_REVIEWER", "d")
    policy = MarkPolicy(100, 220, 40, 10, drawdown, 5000, 0, True)
    broker = (BrokerMark(100, 0, 0, 0, HEX),
              BrokerMark(135, 0, 0, 1, HEX),
              BrokerMark(155, -2000, 10, 0, HEX),
              BrokerMark(175, 1000, 10, 0, HEX),
              BrokerMark(205, 1000, 0, 0, HEX),
              BrokerMark(220, 1000, 0, 0, HEX))
    books = (BookMark(155, "MNQH2027", 154, 154, 998, 999, HEX),
             BookMark(175, "MNQH2027", 174, 174, 1004, 1005, HEX))
    scope = (stable_hash(c), result.report_sha256, stable_hash(policy))
    mc = sign(o, "apex-paper-broker-marks", 230, stable_hash((scope, broker)))
    qc = sign(data, "apex-paper-quote-marks", 230, stable_hash((scope, books)))
    return c, result, policy, broker, books, mc, o[1], qc, data[1]


class IntradayTests(unittest.TestCase):
    def test_independent_sampled_mark(self):
        with tempfile.TemporaryDirectory() as d:
            args = marks_fixture(Path(d)/"journal")
            report = reconcile(*args)
            self.assertEqual(report.status, "OBSERVED_MARKS_RECONCILED")
            self.assertEqual(report.max_observed_liquidation_drawdown_cents, 2000)
            self.assertEqual(report.samples[-1].liquidation_cents, 1000)
            self.assertFalse(report.establishes_continuous_intraday_drawdown)

    def test_hidden_intraday_breach_despite_positive_close(self):
        with tempfile.TemporaryDirectory() as d:
            report = reconcile(*marks_fixture(Path(d)/"journal", drawdown=1500))
            self.assertIn("BROKER_DRAWDOWN_BREACH", report.blockers)
            self.assertIn("LIQUIDATION_DRAWDOWN_BREACH", report.blockers)
            self.assertEqual(report.samples[-1].broker_equity_cents, 1000)
            self.assertEqual(report.status, "BLOCKED")

    def test_tampered_quote_refused(self):
        with tempfile.TemporaryDirectory() as d:
            args = list(marks_fixture(Path(d)/"journal"))
            args[4] = (replace(args[4][0], bid=997), args[4][1])
            with self.assertRaises(ValueError):
                reconcile(*args)


class BridgeTests(unittest.TestCase):
    def test_exact_fill_binding_and_mark_join(self):
        from scorpion.apex_paper_bridge import join
        from scorpion.apex_paper_evidence import AccountRule, Journal

        with tempfile.TemporaryDirectory() as d:
            args, result, _, _ = roundtrip(Path(d)/"journal")
            c, _, r, o = args
            md = key("MARKET_DATA_REVIEWER", "md")
            rule = AccountRule(c.account, c.venue, "PAPER", 1, 500, 10, 10000, True, HEX)
            journal = Journal(c.identity, c.account, c.venue, "PAPER", c.seal_sha256,
                              c.strategy_sha256, stable_hash(c.intents), 100, 220, 2, 0, 0, 0, 0,
                              1000, HEX)
            jc = sign(o, "apex-paper-execution-export", 230,
                      stable_hash((journal, result.fills)))
            rc = sign(r, "apex-paper-account-rules", 90, stable_hash(rule))
            ic = sign(r, "apex-paper-intent-roster", 90, stable_hash((
                c.identity, c.account, c.seal_sha256, c.strategy_sha256, c.intents)))
            policy = MarkPolicy(100, 220, 60, 10, 10000, 0, 0, True)
            broker = (BrokerMark(100, 0, 0, 0, HEX), BrokerMark(150, -2000, 10, 0, HEX),
                      BrokerMark(205, 1000, 0, 0, HEX), BrokerMark(220, 1000, 0, 0, HEX))
            books = (BookMark(150, "MNQH2027", 149, 149, 998, 999, HEX),)
            scope = (stable_hash(c), result.report_sha256, stable_hash(policy))
            mc = sign(o, "apex-paper-broker-marks", 230, stable_hash((scope, broker)))
            qc = sign(md, "apex-paper-quote-marks", 230, stable_hash((scope, books)))
            values = (c, result, journal, result.fills, jc, o[1], rule, rc, ic, r[1],
                      policy, broker, books, mc, qc, md[1])
            report = join(*values)
            self.assertEqual(report.status, "PAPER_EVIDENCE_READY_FOR_INDEPENDENT_REVIEW")
            self.assertFalse(report.authorizes_orders)
            with self.assertRaisesRegex(ValueError, "provider/journal"):
                join(*values[:3], (replace(result.fills[0], fee_cents=1), result.fills[1]),
                     *values[4:])

    def test_old_checkpoint_not_current(self):
        args = fixture()
        c, approval, r, o = args
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            initialize(path, c, approval, r[1], o[1])
            a = add(path, args, None, "RESERVE", "entry", 120)
            point = Checkpoint(stable_hash(c), a.sequence, a.head_sha256)
            proof = sign(o, "apex-paper-order-checkpoint", 121, stable_hash(point))
            a = add(path, args, a, "ACK", "entry", 130, venue="v")
            report = audit(path, c, approval, r[1], o[1], point, proof)
            self.assertFalse(report.checkpoint_verified)
            self.assertEqual(report.sequence, 2)

    def test_expired_entry_refusal(self):
        args = fixture()
        c, approval, r, o = args
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal"
            initialize(path, c, approval, r[1], o[1])
            with self.assertRaises(ValueError):
                add(path, args, None, "RESERVE", "entry", 215)
            self.assertEqual(audit(path, c, approval, r[1], o[1]).sequence, 0)


class InferenceTests(unittest.TestCase):
    @staticmethod
    def fixture():
        from test_apex_wave6 import native_fixture
        from test_apex_wave7 import runners

        from scorpion.apex_native import NS
        from scorpion.apex_runner_native import Session
        from scorpion.apex_session_inference import Family

        plan = native_fixture()[0]
        report = runners()
        plan = replace(plan, signals=tuple(replace(plan.signals[0], identity=f"s{i}",
                       event_ms=100+1000*i, received_ms=110+1000*i) for i in range(8)))
        paths = tuple(replace(row, signal=f"s{i}", marks=tuple(
                      replace(m, ns=m.ns+1000*i*NS) for m in row.marks))
                      for i in range(8) for row in report.paths)
        report = replace(report, plan_sha256=stable_hash(plan), paths=paths)
        report = InferenceTests.rehash(report)
        family = Family("family", stable_hash(plan), report.policy_sha256,
                        tuple(Session(f"ses{i}", (80+1000*i)*NS, (220+1000*i)*NS,
                                      (f"s{i}",)) for i in range(8)),
                        "split", ("base",), 0, (0, 1), 10000, 500)
        return plan, report, family

    @staticmethod
    def rehash(report):
        raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
        return replace(report, report_sha256=stable_hash(("apex-native-runners-v1", raw)))

    @staticmethod
    def signed(plan, report, family, sealed=None):
        from scorpion.apex_session_inference import evaluate

        custodian, researcher = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        seal = sign(custodian, "apex-session-family-seal", 10, stable_hash(sealed or family))
        proof = sign(researcher, "apex-session-family-observation", 8000,
                     stable_hash((stable_hash(family), report.report_sha256)))
        return evaluate(plan, report, family, seal, custodian[1], proof, researcher[1])

    def test_joint_exact_and_missing_family(self):
        from scorpion.apex_transfer import Rational

        plan, report, family = self.fixture()
        result = self.signed(plan, report, family)
        self.assertEqual(result.enumeration_count, 256)
        for cell in result.cells:
            self.assertEqual(cell.raw_one_sided_p, Rational(1, 256))
            self.assertEqual(cell.max_stat_adjusted_p, Rational(1, 256))
            self.assertTrue(cell.conditional_threshold_crossed)
        self.assertFalse(result.authorizes_promotion)
        self.assertFalse(result.establishes_out_of_sample_alpha)
        row = next(r for r in report.paths if r.policy == "base" and r.stress_ticks == 0
                   and r.delay_ms == 0)
        degraded = self.rehash(replace(report, paths=tuple(
            replace(r, net_cents=None, state="UNKNOWN") if r == row else r
            for r in report.paths)))
        missing = self.signed(plan, degraded, family)
        self.assertEqual(missing.enumeration_count, 0)
        self.assertEqual(missing.cells[0].matched_signals, 7)
        self.assertEqual(missing.cells[0].clipped_mean_lower, Rational(-1625, 2))
        self.assertTrue(all(c.raw_one_sided_p is None for c in missing.cells))

    def test_seal_and_roster_tamper(self):
        plan, report, family = self.fixture()
        with self.assertRaises(ValueError):
            self.signed(plan, report, replace(family, clip_cents=20000), sealed=family)
        with self.assertRaises(ValueError):
            self.signed(plan, self.rehash(replace(report, paths=report.paths[1:])), family)

    def test_gray_code_matches_independent_brute_force(self):
        from itertools import product

        from scorpion.apex_transfer import Rational

        plan, report, family = self.fixture()
        # Distinct stress-cell contrasts, including losing sessions and ties.
        scores = ((-2, 3, 0, 7, -5, 8, 2, 1), (5, -3, 9, 1, 0, -1, 4, 2))
        baseline = {(r.signal, r.delay_ms, r.stress_ticks): r.net_cents
                    for r in report.paths if r.policy == "split"}
        paths = tuple(replace(r, net_cents=baseline[r.signal, 0, r.stress_ticks]
                              + scores[r.stress_ticks][int(r.signal[1:])])
                      if r.policy == "base" and r.delay_ms == 0 else r for r in report.paths)
        report = self.rehash(replace(report, paths=paths))
        result = self.signed(plan, report, family)
        permutations = [tuple(sum(a*b for a, b in zip(cell, signs, strict=True))
                              for cell in scores) for signs in product((-1, 1), repeat=8)]
        from fractions import Fraction

        for j, cell in enumerate(result.cells):
            raw = sum(row[j] >= sum(scores[j]) for row in permutations)
            adjusted = sum(max(row) >= sum(scores[j]) for row in permutations)
            self.assertEqual(cell.raw_one_sided_p, Rational.of(Fraction(raw, 256)))
            self.assertEqual(cell.max_stat_adjusted_p, Rational.of(Fraction(adjusted, 256)))
