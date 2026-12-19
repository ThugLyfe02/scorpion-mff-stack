from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, sign
from test_apex_wave9 import add, fixture

from scorpion.apex_entry_verdict import Verdict
from scorpion.apex_paper_lifecycle import GENESIS, Checkpoint, Event, audit, initialize
from scorpion.apex_review_coordinator import Dossier
from scorpion.apex_reviewed_reservation import order_identity, reserve
from scorpion.apex_transfer import Rational
from scorpion.provenance import stable_hash


class ShadowReservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/"journal"
        self.c, self.approval, self.r, self.o = fixture()
        initialize(self.path, self.c, self.approval, self.r[1], self.o[1])
        self.cp = Checkpoint(stable_hash(self.c), 0, GENESIS)
        self.pc = sign(self.o, "apex-paper-order-checkpoint", 118, stable_hash(self.cp))
        a = audit(self.path, self.c, self.approval, self.r[1], self.o[1], self.cp, self.pc)
        i = self.c.intents[0]
        values = (stable_hash(self.c), stable_hash(i), a.report_sha256, HEX, HEX, HEX,
                  120, 140, 1, 20, 1, 100, (), "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
        self.v = Verdict(*values, stable_hash(("apex-entry-verdict-v1", values)))
        fields = (stable_hash(self.c), stable_hash(i), HEX, self.v.report_sha256, HEX,
                  120, 135, 2, 2, 2, Rational(-1, 5), (), (),
                  "PAPER_CANDIDATE_FOR_HUMAN_REVIEW")
        self.d = Dossier(*fields, stable_hash(("apex-paper-review-dossier-v1", fields)))
        self.e = Event(stable_hash(self.c), 1, GENESIS, "RESERVE",
                       order_identity(self.d, self.v), i.identity, "ENTRY", i.quantity, 122)
        self.rc = sign(self.r, "apex-reviewed-shadow-reservation", 121,
                       stable_hash((self.d, self.v, self.e)))
        self.ec = sign(self.r, "apex-paper-order-event", 122, stable_hash(self.e))

    def submit(self, clock=lambda: 123, event=None, claim=None, dossier=None):
        return reserve(self.path, self.c, self.approval, self.r[1], self.o[1],
                       self.cp, self.pc, dossier or self.d, self.v, claim or self.rc,
                       event or self.e, self.ec, clock)

    def current(self):
        return audit(self.path, self.c, self.approval, self.r[1], self.o[1])

    def test_concurrent_single_consumption(self):
        def attempt(_):
            try:
                return self.submit()
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        receipts = [r for r in results if r is not None]
        self.assertEqual(len(receipts), 1)
        self.assertFalse(receipts[0].authorizes_orders)
        self.assertEqual(self.current().reserved_entry_micro, 10)
        self.assertEqual(self.current().sequence, 1)
        with self.assertRaises(ValueError):
            self.submit()

    def test_expiry_rechecked_inside_transaction(self):
        clock = iter((123, 135))
        with self.assertRaises(ValueError):
            self.submit(clock=lambda: next(clock))
        self.assertEqual(self.current().sequence, 0)

    def test_expiry_after_insert_rolls_back(self):
        clock = iter((123, 124, 135))
        with self.assertRaises(ValueError):
            self.submit(clock=lambda: next(clock))
        self.assertEqual(self.current().sequence, 0)

    def test_intervening_journal_change(self):
        add(self.path, (self.c, self.approval, self.r, self.o), None, "RESERVE", "other", 123)
        with self.assertRaises(ValueError):
            self.submit()
        self.assertEqual(self.current().sequence, 1)

    def test_tamper_and_expiration(self):
        for kwargs in (dict(event=replace(self.e, quantity=1)),
                       dict(event=replace(self.e, order="different")),
                       dict(dossier=replace(self.d, authorizes_orders=True)),
                       dict(claim=replace(self.rc, payload_sha256=HEX)),
                       dict(clock=lambda: 135)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.submit(**kwargs)
        self.assertEqual(self.current().sequence, 0)
