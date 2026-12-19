from __future__ import annotations

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_apex_wave33 as previous
from test_apex_wave5 import HEX, sign

from scorpion import apex_demo_management as mg
from scorpion import apex_demo_outbox as outbox
from scorpion import apex_tradovate_ws as ws
from scorpion.apex_demo_brackets import ApprovedBracket, Bracket
from scorpion.apex_paper_lifecycle import GENESIS
from scorpion.apex_tradovate_transport import Client, Response, TransportFailure, collect
from scorpion.provenance import stable_hash


class VenueReader(previous.Reader):
    def __init__(self, p, *, orders=(), net=0, extra=()):
        super().__init__(p, orders=orders)
        self.net = net
        self.extra = extra

    def get(self, path, query=None):
        result = super().get(path, query)
        if path == "position/list":
            payload = [{"accountId": 123, "contractId": 456, "netPos": self.net}, *self.extra]
            return Response(payload, stable_hash(payload))
        return result


class Wave34(unittest.TestCase):
    def setUp(self):
        self.f = previous.CanaryTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def bracket(self):
        f = self.f
        b = Bracket(stable_hash(f.ticket), 999, 1002, 10, 100)
        return ApprovedBracket(b, sign(f.r, "apex-demo-bracket-permit", 129, stable_hash(b)))

    def submit(self, bracket=True):
        f = self.f
        return outbox.dispatch(f.outbox, f.p, f.seal, f.keys, f.ticket, f.permit,
                               f.fresh, GENESIS, lambda _: Response({"orderId": 78}, HEX),
                               lambda: 131, bracket=self.bracket() if bracket else None)

    def row(self, oid=78, status="Working", *, side="Buy", client=None, contract=456):
        return {"accountId": 123, "contractId": contract, "id": oid, "action": side,
                "ordStatus": status,
                "clOrdId": self.f.ticket.order.client_id if oid == 78 else client}

    def grant(self, state, *, children=False, native=False):
        f = self.f
        owned = (mg.Owned(78, "ENTRY", f.ticket.order.client_id),)
        if children:
            owned += (mg.Owned(79, "STOP", None), mg.Owned(80, "TARGET", None))
        g = mg.Grant(stable_hash(f.p), state.head_sha256, 456, owned, 133, 150, 450,
                     HEX if native else None)
        return g, sign(f.r, "apex-demo-management-grant", 134, stable_hash(g))

    def probe(self, rows, *, now=151, net=0, extra=()):
        f = self.f
        p = collect(f.p, VenueReader(f.p, orders=rows, net=net, extra=extra), lambda: now)
        return p, sign(f.o, "apex-venue-observation", now+1, p.report_sha256)

    def decision(self, state, g, gc, rows, *, now=151, net=0, halt=False, extra=()):
        f = self.f
        p, pc = self.probe(rows, now=now, net=net, extra=extra)
        return mg.decide(f.p, state, g, gc, f.r[1], p, pc, f.o[1], now+2, halt=halt)

    def step(self, state, g, gc, ledger, head, rows, sender, *, now=151, net=0):
        f = self.f
        p, pc = self.probe(rows, now=now, net=net)
        return mg.dispatch(ledger, f.p, state, g, gc, f.r[1], p, pc, f.o[1], head,
                           lambda: now+2, False, sender)

    def test_native_bracket_persisted(self):
        b = self.bracket()
        b.check_reservation(self.f.res)
        state = self.submit()
        self.assertEqual(state.attempt.bracket, b)
        self.assertEqual(self.f.inspect(), state)
        self.assertFalse(state.authorizes_live_orders)

    def test_bracket_geometry_budget_and_signature(self):
        f = self.f
        b = self.bracket()
        for changes in ({"stop_ticks": 1000}, {"target_ticks": 999},
                        {"stop_ticks": 997}, {"ticket_sha256": HEX}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(b.bracket, **changes).check(f.ticket)
        too_large = replace(b, bracket=replace(b.bracket, stress_budget_cents=101))
        with self.assertRaises(ValueError):
            too_large.check_reservation(f.res)
        with self.assertRaises(ValueError):
            replace(b, bracket=replace(b.bracket, target_ticks=1003)).validate(
                f.ticket, f.p, f.r[1], 131)

    def test_bracket_short_geometry(self):
        t = replace(self.f.ticket, order=replace(self.f.ticket.order, side=-1))
        Bracket(stable_hash(t), 1001, 998, 10, 100).check(t)

    def test_rest_payloads_and_live_denials(self):
        demo = Client("DEMO", "test-token")
        with patch.object(demo, "_request") as request:
            demo.place_demo_bracket(self.f.ticket.order, 999, 1002)
            _, endpoint, _, data = request.call_args.args
            self.assertEqual(endpoint, "order/placeOSO")
            self.assertEqual(data["bracket1"], {"action": "Sell", "orderType": "Stop",
                                               "stopPrice": 249.75})
            self.assertEqual(data["bracket2"], {"action": "Sell", "orderType": "Limit",
                                               "price": 250.5})
            demo.cancel_demo(78)
            self.assertEqual(request.call_args.args[3], {"orderId": 78, "isAutomated": True})
            demo.liquidate_demo(123, 456)
            self.assertEqual(request.call_args.args[3], {"accountId": 123, "contractId": 456,
                                                         "admin": False})
        live = Client("LIVE_READ_ONLY", "test-token")
        with patch.object(live, "_opener") as opener:
            for fn in (lambda: live.place_demo_bracket(self.f.ticket.order, 999, 1002),
                       lambda: live.cancel_demo(78), lambda: live.liquidate_demo(123, 456)):
                with self.assertRaises(ValueError):
                    fn()
            opener.open.assert_not_called()

    def test_timeout_halt_and_flat(self):
        state = self.submit()
        g, gc = self.grant(state)
        rows = [self.row()]
        self.assertEqual(self.decision(state, g, gc, rows, now=140).kind, "MONITOR")
        self.assertEqual(self.decision(state, g, gc, rows, now=140, halt=True).kind, "CANCEL")
        self.assertEqual(self.decision(state, g, gc, rows).target, 78)
        self.assertEqual(self.decision(state, g, gc, [self.row(status="Canceled")]).kind,
                         "FLAT_OBSERVED")

    def test_unknown_orders_positions_or_ownership_block(self):
        state = self.submit()
        g, gc = self.grant(state)
        for rows, net, extra in (
            ([self.row(status="Undocumented")], 0, ()),
            ([self.row(), self.row(91)], 0, ()),
            ([], 0, ()),
            ([self.row(side="Sell")], 0, ()),
            ([self.row()], 2, ()),
            ([self.row()], -1, ()),
            ([self.row()], 0, ({"accountId": 123, "contractId": 999, "netPos": 1},)),
        ):
            with self.subTest(rows=rows, net=net, extra=extra):
                self.assertEqual(self.decision(state, g, gc, rows, net=net, extra=extra).kind,
                                 "OPERATOR")

    def test_open_position_never_cancels_stop(self):
        state = self.submit()
        rows = [self.row(status="Filled"), self.row(79, side="Sell"), self.row(80, side="Sell")]
        g, gc = self.grant(state, children=True)
        self.assertEqual(self.decision(state, g, gc, rows, net=1).kind, "OPERATOR")
        g, gc = self.grant(state, children=True, native=True)
        d = self.decision(state, g, gc, rows, net=1)
        self.assertEqual((d.kind, d.target), ("LIQUIDATE", 456))
        self.assertFalse(d.authorizes_live_orders)

    def test_cancel_commit_before_send_and_postcondition(self):
        state = self.submit()
        g, gc = self.grant(state, children=True)
        ledger = self.f.root/"management"
        mg.initialize(ledger, g)
        rows = [self.row(), self.row(79, side="Sell"), self.row(80, side="Sell")]

        def sender(d):
            h = mg.inspect(ledger, g, None)
            self.assertEqual(len(h.actions), 1)
            self.assertEqual(len(h.receipts), 0)
            self.assertEqual(d.target, 78)
            return Response({}, HEX)

        d, h = self.step(state, g, gc, ledger, GENESIS, rows, sender)
        self.assertEqual(d.kind, "CANCEL")
        self.assertEqual(h.receipts[0].outcome, "RESPONSE_UNCONFIRMED")
        with self.assertRaises(ValueError):
            self.step(state, g, gc, ledger, h.head, rows, self.fail, now=160)
        rows[0] = self.row(status="Canceled")
        d, h = self.step(state, g, gc, ledger, h.head, rows,
                         lambda _: Response({}, HEX), now=160)
        self.assertEqual(d.target, 79)
        rows[1] = self.row(79, status="Canceled", side="Sell")
        d, h = self.step(state, g, gc, ledger, h.head, rows,
                         lambda _: Response({}, HEX), now=170)
        self.assertEqual(d.target, 80)
        rows[2] = self.row(80, status="Canceled", side="Sell")
        d, h = self.step(state, g, gc, ledger, h.head, rows, self.fail, now=180)
        self.assertEqual(d.kind, "FLAT_OBSERVED")
        self.assertEqual(len(h.actions), 3)

    def test_ambiguous_management_never_retries(self):
        state = self.submit()
        g, gc = self.grant(state)
        ledger = self.f.root/"management"
        mg.initialize(ledger, g)

        def timeout(_):
            raise TransportFailure("timeout")

        _, h = self.step(state, g, gc, ledger, GENESIS, [self.row()], timeout)
        self.assertEqual(h.receipts[0].outcome, "AMBIGUOUS")
        with self.assertRaises(ValueError):
            self.step(state, g, gc, ledger, h.head, [self.row(status="Canceled")],
                      self.fail, now=160)

    def test_crash_management_never_retries(self):
        state = self.submit()
        g, gc = self.grant(state)
        ledger = self.f.root/"management"
        mg.initialize(ledger, g)

        def crash(_):
            raise RuntimeError("crash")

        with self.assertRaises(RuntimeError):
            self.step(state, g, gc, ledger, GENESIS, [self.row()], crash)
        h = mg.inspect(ledger, g, None)
        self.assertEqual(len(h.actions), 1)
        self.assertEqual(len(h.receipts), 0)
        with self.assertRaises(ValueError):
            self.step(state, g, gc, ledger, h.head, [self.row()], self.fail, now=160)

    def test_native_liquidation_requires_flat_postcondition(self):
        state = self.submit()
        g, gc = self.grant(state, native=True)
        ledger = self.f.root/"management"
        mg.initialize(ledger, g)
        rows = [self.row(status="Filled")]
        d, h = self.step(state, g, gc, ledger, GENESIS, rows,
                         lambda _: Response({}, HEX), net=1)
        self.assertEqual(d.kind, "LIQUIDATE")
        with self.assertRaises(ValueError):
            self.step(state, g, gc, ledger, h.head, rows, self.fail, now=160, net=1)
        d, _ = self.step(state, g, gc, ledger, h.head, rows, self.fail, now=160)
        self.assertEqual(d.kind, "FLAT_OBSERVED")

    def socket(self):
        monitor = ws.Monitor(self.f.p, 99, 140)
        self.assertEqual(monitor.feed("o"), ("AUTH",))
        self.assertEqual(monitor.feed('a[{"i":1,"s":200}]'), ("SYNC",))
        baseline = {"i": 2, "s": 200, "d": {"positions": [], "orders": [self.row()]}}
        self.assertEqual(monitor.feed("a"+json.dumps([baseline])), ())
        return monitor

    def event(self, kind, entity, change="Updated"):
        return "a"+json.dumps([{"e": "props", "d": {"entityType": kind,
                                                    "eventType": change, "entity": entity}}])

    def test_stream_observes_execution_and_reconciles(self):
        m = self.socket()
        m.feed(self.event("order", self.row(status="Filled")))
        m.feed(self.event("position", {"accountId": 123, "contractId": 456, "netPos": 1}))
        fill = self.event("fill", {"id": 555, "orderId": 78, "qty": 1})
        m.feed(fill)
        m.feed(fill)
        self.assertEqual(m.feed("h"), ("HEARTBEAT",))
        capture = m.report(145)
        self.assertEqual(capture.execution_event_count, 1)
        self.assertFalse(capture.authorizes_orders)
        self.assertFalse(capture.establishes_complete_history)
        probe, _ = self.probe([self.row(status="Filled")], net=1)
        self.assertEqual(ws.compare(self.f.p, capture, probe, 153), ())
        probe, _ = self.probe([self.row()], net=0)
        self.assertIn("POSITION_STATE_DISAGREEMENT", ws.compare(self.f.p, capture, probe, 153))

    def test_stream_unknown_conflicting_and_invalid_frames(self):
        for frame in ('a[{"e":"props","e":"props"}]', "c[1000]",
                      self.event("fill", {"id": 555, "orderId": 999}),
                      self.event("order", self.row(), "Deleted")):
            m = self.socket()
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                m.feed(frame)
            self.assertEqual(m.report(145).state, "DEGRADED_REST_RESYNC_REQUIRED")
        m = self.socket()
        m.feed(self.event("fill", {"id": 555, "orderId": 78, "qty": 1}))
        with self.assertRaises(ValueError):
            m.feed(self.event("fill", {"id": 555, "orderId": 78, "qty": 2}))

    def test_stream_auth_and_snapshot_require_success(self):
        m = ws.Monitor(self.f.p, 99, 140)
        m.feed("o")
        with self.assertRaises(ValueError):
            m.feed('a[{"i":1,"s":401}]')
        m = ws.Monitor(self.f.p, 99, 140)
        m.feed("o")
        m.feed('a[{"i":1,"s":200}]')
        with self.assertRaises(ValueError):
            m.feed('a[{"i":2,"s":200,"d":{}}]')


if __name__ == "__main__":
    unittest.main()
