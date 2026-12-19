from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import fixture

from scorpion import apex_loss_memory as memory
from scorpion import apex_online_drawdown as online
from scorpion.apex_execution_gate import evaluate
from scorpion.apex_gate_types import Admission, Enrolled, Enrollment
from scorpion.apex_intraday_paper import BookMark, BrokerMark
from scorpion.apex_loss_recovery import Report
from scorpion.apex_paper_lifecycle import (
    GENESIS,
    Checkpoint,
    EntryGuard,
    Event,
    append,
    audit,
    initialize,
)
from scorpion.provenance import stable_hash


class ProtectedEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"protected"
        self.archive = Path(tmp.name)/"archive"
        c, _, self.r, self.o = fixture()
        self.c = replace(c, identity="guarded-first")
        self.cu = key("CUSTODIAN", "gate-cu")
        self.md = key("MARKET_DATA_REVIEWER", "gate-md")
        self.ctx = key("SOURCE_OBSERVER", "gate-context")
        self.keys = {k[1].key_id: k[1] for k in (self.r, self.o, self.cu, self.md, self.ctx)}
        self.approval = sign(self.r, "apex-paper-campaign", 90, stable_hash(self.c))
        self.p = memory.Policy(c.account, c.venue, (stable_hash(self.c), HEX),
                               self.r[1].key_id, self.o[1].key_id, self.ctx[1].key_id,
                               10000, 10000, 2, 100, 10000, 10, (10000, 5000, 0))
        self.seal = sign(self.cu, "apex-loss-memory-policy", 91, stable_hash(self.p))
        memory.initialize(self.archive, self.p, self.seal, self.keys)
        self.m = memory.read(self.archive, self.p, self.seal, self.keys, GENESIS)
        self.pin = memory.binding(self.p, self.seal, self.keys)
        e = Enrollment(stable_hash(self.c), stable_hash(self.p), self.pin, GENESIS,
                       self.m.report_sha256, self.md[1].key_id, 20, 10, 10, 100, 5000, 1)
        self.enrolled = Enrolled(e, sign(self.cu, "apex-entry-gate-enrollment", 95,
                                         stable_hash(e)), self.cu[1], self.md[1])
        initialize(self.path, self.c, self.approval, self.r[1], self.o[1],
                   enrollment=self.enrolled)
        self.cp = Checkpoint(stable_hash(self.c), 0, GENESIS)
        self.pc = sign(self.o, "apex-paper-order-checkpoint", 119, stable_hash(self.cp))
        self.a = self.audit()
        self.event = Event(stable_hash(self.c), 1, GENESIS, "RESERVE", "entry", "i",
                           "ENTRY", 10, 123)
        self.ec = sign(self.r, "apex-paper-order-event", 123, stable_hash(self.event))
        values = (stable_hash(self.c), HEX, self.a.report_sha256, HEX, HEX, HEX,
                  stable_hash(self.c.intents[0]), 120, 129, (), HEX, 0, 0, 0, 0, 0, 0,
                  None, (), 0, None, None, 10, 10000, 10, 1000, (),
                  "POST_LOSS_PAPER_REVIEW_READY")
        self.recovery = Report(*values, stable_hash(("apex-post-loss-review-v1", values)))

    def audit(self):
        return audit(self.path, self.c, self.approval, self.r[1], self.o[1], self.cp, self.pc)

    def marks(self, a=None, broker=None, books=(), now=120):
        if a is None:
            a = self.a
        if broker is None:
            broker = (BrokerMark(100, 0, 0, 0, HEX), BrokerMark(119, 0, 0, 0, HEX))
        scope = (stable_hash(self.enrolled), a.report_sha256, self.m.report_sha256)
        bc = sign(self.o, "apex-online-broker-marks", now, stable_hash((scope, broker)))
        qc = sign(self.md, "apex-online-quote-marks", now, stable_hash((scope, books)))
        return online.evaluate(self.c, a, self.enrolled, self.m, broker, books, bc,
                               self.o[1], qc, self.md[1], now)

    def gate(self, marks=None):
        return evaluate(self.enrolled, self.c, self.p, self.pin, self.m, self.a,
                        self.recovery, marks or self.marks(), self.event)

    def proof(self):
        ticket = self.gate().ticket
        self.assertIsNotNone(ticket)
        r = sign(self.r, "apex-entry-gate-review", 121, stable_hash(ticket))
        o = sign(self.o, "apex-entry-gate-observer", 122, stable_hash((ticket, r)))
        return Admission(ticket, r, o)

    def submit(self, proof=None, clock=None, event=None):
        return append(self.path, self.c, self.approval, self.r[1], self.o[1],
                      event or self.event, self.ec, 123, self.cp, self.pc,
                      guard=EntryGuard(self.a.report_sha256, 129),
                      clock_ms=clock or (lambda: 123), admission=proof)

    def test_no_legacy_downgrade_and_atomic_gate(self):
        with self.assertRaises(ValueError):
            initialize(self.path.with_name("unprotected"), self.c, self.approval,
                       self.r[1], self.o[1])
        with self.assertRaises(ValueError):
            append(self.path, self.c, self.approval, self.r[1], self.o[1], self.event,
                   self.ec, 123)
        with self.assertRaises(ValueError):
            self.submit()
        proof = self.proof()
        times = iter((123, 129))
        with self.assertRaises(ValueError):
            self.submit(proof, lambda: next(times))
        self.assertEqual(self.audit().sequence, 0)
        result = self.submit(proof)
        self.assertEqual(result.sequence, 1)
        self.assertEqual(result.reserved_entry_micro, 10)
        self.assertFalse(result.authorizes_orders)
        self.assertNotEqual(result.head_sha256,
                            stable_hash(("apex-paper-event-v1", self.event, self.ec)))
        with self.assertRaises(ValueError):
            self.submit(proof)
        self.assertEqual(self.audit().sequence, 1)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM admission")
        with self.assertRaises(ValueError):
            self.audit()

    def test_proof_binds_event_and_non_entry_recovery_available(self):
        proof = self.proof()
        with self.assertRaises(ValueError):
            self.submit(proof, event=replace(self.event, order="other"))
        wrong = sign(self.o, "apex-entry-gate-observer", 122, HEX)
        with self.assertRaises(ValueError):
            self.submit(replace(proof, observer_claim=wrong))
        a = self.submit(proof)

        def event(kind, order, time, leg="ENTRY", **kwargs):
            nonlocal a
            e = Event(stable_hash(self.c), a.sequence+1, a.head_sha256, kind, order, "i",
                      leg, 10, time, **kwargs)
            s = sign(self.r if kind == "RESERVE" else self.o,
                     "apex-paper-order-event", time, stable_hash(e))
            a = append(self.path, self.c, self.approval, self.r[1], self.o[1], e, s, time)
        event("ACK", "entry", 124, venue_order="v")
        event("FILL", "entry", 125, venue_order="v", fill_id="f1", executed_ms=125,
              price_ticks=1000, fee_cents=500)
        event("RESERVE", "exit", 130, leg="EXIT")
        event("ACK", "exit", 131, leg="EXIT", venue_order="v2")
        event("FILL", "exit", 132, leg="EXIT", venue_order="v2", fill_id="f2",
              executed_ms=132, price_ticks=997, fee_cents=500)
        self.assertEqual(a.open_micro, 0)
        self.assertEqual(self.audit().sequence, 6)
        cp = Checkpoint(stable_hash(self.c), a.sequence, a.head_sha256)
        pc = sign(self.o, "apex-paper-order-checkpoint", 135, stable_hash(cp))
        a = audit(self.path, self.c, self.approval, self.r[1], self.o[1], cp, pc)
        # Open exposure at 126: bid 990 less one stress tick, plus fees.
        b = (BrokerMark(100, 0, 0, 0, HEX), BrokerMark(119, 0, 0, 0, HEX),
             BrokerMark(126, -6500, 10, 0, HEX), BrokerMark(136, -2500, 0, 0, HEX))
        q = (BookMark(126, self.c.intents[0].symbol, 124, 125, 990, 991, HEX),)
        report = self.marks(a, b, q, now=137)
        self.assertEqual(report.max_sampled_drawdown_cents, 6500)
        self.assertIn("SAMPLED_DRAWDOWN_LIMIT", report.blockers)
        self.assertEqual(report.remaining_drawdown_cents, 0)
        self.assertFalse(report.establishes_continuous_loss_bound)
        self.assertIn("MARK_QUOTE_UNAVAILABLE", self.marks(a, b, (), now=137).blockers)

    def test_bad_mark_gap_or_wrong_archive_blocks(self):
        b = (BrokerMark(100, 0, 0, 0, HEX), BrokerMark(119, -1000, 0, 0, HEX))
        bad = self.gate(self.marks(broker=b))
        self.assertIn("MARK_EQUITY_MISMATCH", bad.blockers)
        self.assertIsNone(bad.ticket)
        with self.assertRaises(ValueError):
            evaluate(self.enrolled, self.c, self.p, self.pin, replace(self.m, head_sha256=HEX),
                     self.a, self.recovery, self.marks(), self.event)
        with (memory.locked_read(self.archive, self.p, self.seal, self.keys, GENESIS),
              sqlite3.connect(self.archive, timeout=0.01) as db,
              self.assertRaises(sqlite3.OperationalError)):
            db.execute("BEGIN IMMEDIATE")

    def test_two_concurrent_consumers_one_commit(self):
        proof = self.proof()

        def attempt(_):
            try:
                self.submit(proof)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(attempt, range(2)))
        self.assertEqual(sum(outcomes), 1)
        self.assertEqual(self.audit().sequence, 1)


if __name__ == "__main__":
    unittest.main()
