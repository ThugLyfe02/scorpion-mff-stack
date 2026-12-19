from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import fixture

from scorpion import apex_demo_admission as admission
from scorpion import apex_demo_history as history
from scorpion import apex_demo_outbox as outbox
from scorpion import apex_live_readiness as readiness
from scorpion import apex_loss_memory as memory
from scorpion import apex_venue_types as venue
from scorpion.apex_futures import Quote
from scorpion.apex_gate_types import Admission, Enrolled, Enrollment
from scorpion.apex_gate_types import Ticket as GateTicket
from scorpion.apex_paper_lifecycle import (
    GENESIS,
    Checkpoint,
    EntryGuard,
    Event,
    append,
    audit,
    initialize,
)
from scorpion.apex_tradovate_transport import Client, DemoOrder, Response, TransportFailure, collect
from scorpion.provenance import stable_hash


class Reader:
    def __init__(self, p, *, moving=False, account=True, mapping=True, orders=()):
        self.p = p
        self.moving = moving
        self.account = account
        self.mapping = mapping
        self.orders = list(orders)
        self.calls = []

    def get(self, path, query=None):
        self.calls.append((path, query))
        if path == "account/list":
            payload = [{"id": self.p.account_id, "name": self.p.account_name,
                        "active": self.account}]
        elif path == "contract/find":
            m = next(m for m in self.p.mappings if m.venue_symbol == query["name"])
            payload = {"id": m.contract_id if self.mapping else 999, "name": m.venue_symbol}
        elif path == "position/list":
            payload = [{"accountId": self.p.account_id,
                        "contractId": self.p.mappings[0].contract_id,
                        "netPos": 1 if self.moving and len(self.calls) > 4 else 0}]
        elif path == "order/list":
            payload = self.orders
        else:
            raise AssertionError("unexpected endpoint")
        return Response(payload, stable_hash(payload))


class CanaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = self.root/"journal"
        self.outbox = self.root/"outbox"
        c, _, self.r, self.o = fixture()
        self.c = replace(c, identity="guarded-demo", intents=(replace(c.intents[0], quantity=1),))
        self.cu = key("CUSTODIAN", "transport-cu")
        self.md = key("MARKET_DATA_REVIEWER", "transport-md")
        self.keys = {x[1].key_id: x[1] for x in (self.r, self.o, self.cu, self.md)}
        self.p = venue.Policy("DEMO", c.account, 123, "DEMO123", stable_hash(self.c),
                              self.o[1].key_id, self.r[1].key_id, self.md[1].key_id,
                              100, 500, 30, 20, 30, 4, 2,
                              (venue.Mapping(c.intents[0].symbol, "MNQH7", 456, 1, 1000),))
        self.seal = sign(self.cu, "apex-venue-policy", 95, stable_hash(self.p))
        self.approval = sign(self.r, "apex-paper-campaign", 90, stable_hash(self.c))
        e = Enrollment(stable_hash(self.c), HEX, HEX, GENESIS, HEX, self.md[1].key_id,
                       20, 20, 20, 100, 10000, 1)
        self.enrolled = Enrolled(e, sign(self.cu, "apex-entry-gate-enrollment", 95,
                                         stable_hash(e)), self.cu[1], self.md[1])
        initialize(self.journal, self.c, self.approval, self.r[1], self.o[1],
                   enrollment=self.enrolled)
        cp = Checkpoint(stable_hash(self.c), 0, GENESIS)
        cc = sign(self.o, "apex-paper-order-checkpoint", 119, stable_hash(cp))
        a = audit(self.journal, self.c, self.approval, self.r[1], self.o[1], cp, cc)
        ev = Event(stable_hash(self.c), 1, GENESIS, "RESERVE", "demo", "i", "ENTRY", 1, 123)
        ec = sign(self.r, "apex-paper-order-event", 123, stable_hash(ev))
        t = GateTicket(stable_hash(self.enrolled), HEX, GENESIS, a.report_sha256,
                       stable_hash(ev), HEX, HEX, HEX, 120, 155, 1, 1, 500, 100)
        rc = sign(self.r, "apex-entry-gate-review", 121, stable_hash(t))
        oc = sign(self.o, "apex-entry-gate-observer", 122, stable_hash((t, rc)))
        a = append(self.journal, self.c, self.approval, self.r[1], self.o[1], ev, ec, 123,
                   cp, cc, guard=EntryGuard(a.report_sha256, 155), clock_ms=lambda: 123,
                   admission=Admission(t, rc, oc))
        self.cp = Checkpoint(stable_hash(self.c), a.sequence, a.head_sha256)
        self.cc = sign(self.o, "apex-paper-order-checkpoint", 124, stable_hash(self.cp))
        self.res = admission.reservation(self.journal, self.c, self.approval, self.r[1],
                                         self.o[1], self.cp, self.cc)
        self.probe = collect(self.p, Reader(self.p), lambda: 126)
        self.pc = sign(self.o, "apex-venue-observation", 127, self.probe.report_sha256)
        self.quote = Quote(c.intents[0].symbol, 125, 126, 999, 1000, 10, 10)
        self.qc = sign(self.md, "apex-demo-quote", 127,
                       stable_hash((stable_hash(self.p), self.quote)))
        self.ticket = admission.prepare(self.p, self.c, self.res, self.probe, self.pc,
                                        self.quote, self.qc, self.r[1], self.o[1], self.md[1],
                                        1000, 128)
        self.permit = sign(self.r, "apex-demo-transport-permit", 129, stable_hash(self.ticket))
        self.fresh = collect(self.p, Reader(self.p), lambda: 130)
        outbox.initialize(self.outbox, self.p, self.seal, self.keys)

    def submit(self, send, clock=lambda: 131, probe=None):
        return outbox.dispatch(self.outbox, self.p, self.seal, self.keys, self.ticket, self.permit,
                               probe or self.fresh, GENESIS, send, clock)

    def inspect(self):
        return outbox.read(self.outbox, self.p, self.seal, self.keys, None)

    def test_one_shot_concurrent_dispatch(self):
        calls = []

        def send(order):
            calls.append(order)
            self.assertEqual(self.inspect().state, "SENDING_UNKNOWN_NO_RETRY")
            return Response({"orderId": 78}, HEX)

        def attempt(_):
            try:
                return self.submit(send)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(attempt, (1, 2)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(self.inspect().state, "RESPONSE_ORDER_ID_UNCONFIRMED")
        self.assertFalse(self.inspect().authorizes_live_orders)
        self.assertFalse(self.inspect().authorizes_retry)
        with self.assertRaises(ValueError):
            self.submit(send)
        with self.assertRaises(ValueError):
            outbox.read(self.outbox, self.p, self.seal, self.keys, GENESIS)

    def test_timeout_is_ambiguous_and_never_retried(self):
        def send(_):
            raise TransportFailure("simulated timeout")
        state = self.submit(send)
        self.assertEqual(state.state, "AMBIGUOUS")
        self.assertFalse(state.authorizes_retry)
        with self.assertRaises(ValueError):
            self.submit(send)
        probe = collect(self.p, Reader(self.p), lambda: 140)
        claim = sign(self.o, "apex-venue-observation", 141, probe.report_sha256)
        rec = outbox.reconcile(self.p, state, probe, claim, self.o[1], 142)
        self.assertIn("ORDER_IDENTITY_NOT_UNIQUELY_VISIBLE", rec.blockers)
        self.assertFalse(rec.authorizes_retry)

    def test_crash_after_intent_commit_is_not_retried(self):
        def send(_):
            raise RuntimeError("process failure after handoff")
        with self.assertRaises(RuntimeError):
            self.submit(send)
        self.assertEqual(self.inspect().state, "SENDING_UNKNOWN_NO_RETRY")
        with self.assertRaises(ValueError):
            self.submit(send)

    def test_expiry_after_start_never_calls_provider(self):
        times = iter((131, 155))

        def send(_):
            self.fail("expired dispatch reached venue")
        result = self.submit(send, lambda: next(times))
        self.assertEqual(result.state, "NOT_SENT_EXPIRED")
        with self.assertRaises(ValueError):
            self.submit(send)

    def test_changed_state_and_unknown_order_fail_closed(self):
        probe = collect(self.p, Reader(self.p, moving=True), lambda: 130)
        self.assertIn("VENUE_STATE_CHANGED_DURING_PROBE",
                      venue.blockers(self.p, probe, 131, flat=True))
        with self.assertRaises(ValueError):
            self.submit(lambda _: self.fail("changed venue sent"), probe=probe)
        rows = [{"accountId": 123, "contractId": 456, "action": "Buy", "id": 78,
                 "ordStatus": "Undocumented"}]
        probe = collect(self.p, Reader(self.p, orders=rows), lambda: 130)
        self.assertIn("VENUE_WORKING_OR_UNKNOWN_ORDER",
                      venue.blockers(self.p, probe, 131, flat=True))
        with self.assertRaises(ValueError):
            self.submit(lambda _: self.fail("unknown order sent"), probe=probe)
        self.assertEqual(self.inspect().state, "EMPTY")

    def test_visible_response_is_not_fill_or_retry_permission(self):
        state = self.submit(lambda _: Response({"orderId": 78}, HEX))
        rows = [{"accountId": 123, "contractId": 456, "action": "Buy", "id": 78,
                 "ordStatus": "Working", "clOrdId": self.ticket.order.client_id}]
        probe = collect(self.p, Reader(self.p, orders=rows), lambda: 140)
        pc = sign(self.o, "apex-venue-observation", 141, probe.report_sha256)
        result = outbox.reconcile(self.p, state, probe, pc, self.o[1], 142)
        self.assertEqual(result.matched_order_id, 78)
        self.assertIn("ORDER_STILL_WORKING_OR_STATUS_UNKNOWN", result.blockers)
        self.assertFalse(result.establishes_fill_history)
        self.assertFalse(result.authorizes_retry)

    def test_application_error_with_http_success_is_ambiguous(self):
        result = self.submit(lambda _: Response({"failureReason": "UnknownReason"}, HEX))
        self.assertEqual(result.state, "AMBIGUOUS")
        self.assertIsNone(result.outcome.venue_order_id)

    def test_price_collar_and_exact_contract(self):
        self.assertEqual(self.ticket.order.payload()["price"], 250.0)
        with self.assertRaises(ValueError):
            admission.prepare(self.p, self.c, self.res, self.probe, self.pc, self.quote, self.qc,
                              self.r[1], self.o[1], self.md[1], 1003, 128)
        with self.assertRaises(TransportFailure):
            collect(self.p, Reader(self.p, mapping=False), lambda: 130)
        with self.assertRaises(TransportFailure):
            collect(self.p, Reader(self.p, account=False), lambda: 130)
        with self.assertRaises(ValueError):
            venue.Mapping("MNQH2027", "MNQH8", 456, 1, 1000)

    def test_live_read_only_refuses_any_write(self):
        client = Client("LIVE_READ_ONLY", "token-for-test")
        with patch.object(client, "_opener") as opener:
            with self.assertRaises(ValueError):
                client.place_demo(self.ticket.order)
            with self.assertRaises(ValueError):
                client._request("POST", "order/placeorder", None, self.ticket.order.payload())
            with self.assertRaises(ValueError):
                client.get("https://example.com")
            opener.open.assert_not_called()
        with self.assertRaises(ValueError):
            DemoOrder(123, "DEMO123", "NQH7", 1, 1, 1000, "x")

    def test_history_bridge_proposes_ack_then_fill_without_signing(self):
        state = self.submit(lambda _: Response({"orderId": 78}, HEX))
        order = history.Order(78, 456, self.ticket.order.client_id, 1, 1, 1000, "Filled", 134)
        fill = history.Fill("external-f1", 78, 456, 1, 1, 999, 50, 132, 134)
        export = history.Export(123, "DEMO", 100, 136, HEX, True, (order,), (fill,))
        a = self.res.audit

        def report(current, observed, source=export):
            proof = sign(self.o, "apex-demo-account-history", observed,
                         stable_hash((stable_hash(self.p), state.head_sha256,
                                      current.report_sha256, source)))
            return history.evaluate(self.p, self.c, current, state, source, proof,
                                    self.o[1], observed)

        history.verify_prefix(self.journal, self.c, self.approval, self.r[1], self.o[1], state, a)
        ack = report(a, 140).pending_event
        self.assertEqual(ack.kind, "ACK")
        self.assertEqual(a.sequence, 1)
        proof = sign(self.o, "apex-paper-order-event", 140, stable_hash(ack))
        a = append(self.journal, self.c, self.approval, self.r[1], self.o[1], ack, proof, 140)
        cp = Checkpoint(stable_hash(self.c), a.sequence, a.head_sha256)
        cc = sign(self.o, "apex-paper-order-checkpoint", 141, stable_hash(cp))
        a = audit(self.journal, self.c, self.approval, self.r[1], self.o[1], cp, cc)
        ev = report(a, 142).pending_event
        self.assertEqual((ev.kind, ev.fill_id, ev.price_ticks), ("FILL", "external-f1", 999))
        bad = replace(export, fills=(replace(fill, price_ticks=1001),))
        r = report(a, 142, bad)
        self.assertIn("DECLARED_FILL_RISK_OR_LIMIT_VIOLATION", r.blockers)
        self.assertIsNone(r.pending_event)
        self.assertFalse(r.authorizes_orders)
        self.assertFalse(r.authorizes_retry)

    def test_live_readiness_always_refuses_activation(self):
        live = replace(self.p, environment="LIVE_READ_ONLY")
        probe = collect(live, Reader(live), lambda: 140)
        pc = sign(self.o, "apex-venue-observation", 141, probe.report_sha256)
        rp = readiness.Policy(stable_hash(live), HEX, HEX, 2, 2, 10000, 10000, 100)
        rs = sign(self.cu, "apex-live-readiness-policy", 10, stable_hash(rp))
        records = (memory.Record(HEX, 1, HEX, HEX, 20, 30, 31, HEX, HEX, HEX, (), ()),)
        m = memory.Memory(HEX, HEX, 33, records, 0, 0, 0, (), HEX)
        report = readiness.evaluate(rp, rs, live, probe, pc, m, (HEX,), (), self.keys, 142)
        self.assertIn("INSUFFICIENT_PAPER_TRACK_RECORD", report.evidence_blockers)
        self.assertIn("LIVE_ORDER_TRANSPORT_NOT_IMPLEMENTED", report.activation_blockers)
        self.assertFalse(report.authorizes_live_orders)


if __name__ == "__main__":
    unittest.main()
