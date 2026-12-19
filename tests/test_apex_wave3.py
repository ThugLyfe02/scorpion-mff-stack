from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from test_apex_frontier import fixture as frontier_fixture

from scorpion.apex_echo import EchoPolicy, analyze_echo
from scorpion.apex_frontier import analyze_frontier
from scorpion.apex_futures import Quote
from scorpion.apex_futures_cli import _load
from scorpion.apex_gravity import GravityPolicy, analyze_gravity
from scorpion.apex_phantom import PhantomPolicy, analyze_phantom
from scorpion.apex_revisions import Coverage, RevisionEvent, admit_revisions, analyze_revisions
from scorpion.apex_titan import TitanPolicy, analyze_titan
from scorpion.provenance import stable_hash


def shifted_tape(tape: tuple[Quote, ...], shift: int) -> tuple[Quote, ...]:
    return tuple(replace(q, event_ms=q.event_ms+shift, received_ms=q.received_ms+shift)
                 for q in tape)


def titan_policy(loss_cents: int = 10000, max_concurrent: int = 10) -> TitanPolicy:
    return TitanPolicy("MINI", "IMMEDIATE", 0, 0, loss_cents, True, max_concurrent)


class RevisionTests(unittest.TestCase):
    def test_cancel_before_decision_and_post_entry_exit(self) -> None:
        p, t, fp = frontier_fixture()
        coverage = (Coverage("call-1", 1, 200),)
        event = RevisionEvent("call-1", 1, 120, 125, "CANCEL")
        r = analyze_revisions(p, t, coverage, (event,))
        early = next(x for x in r.rows if x.root == "NQ" and x.delay_ms == x.stress_ticks == 0)
        later = next(x for x in r.rows if x.root == "NQ" and x.delay_ms == 20
                     and x.stress_ticks == 0)
        self.assertEqual((early.entry_ms, early.exit_ms), (115, 135))
        self.assertEqual(early.status, "MODELED_INVALIDATION_EXIT")
        self.assertEqual(later.status, "INVALIDATED_BEFORE_DECISION")
        self.assertEqual(later.net2, 0)
        baseline = analyze_frontier(p, t, fp)
        self.assertEqual(next(x for x in baseline.rows if x.root == "NQ"
                              and x.arm == "IMMEDIATE" and x.delay_ms == x.stress_ticks == 0)
                         .exit_ms, 185)
        self.assertFalse(r.authorizes_orders)

    def test_cancel_in_flight_and_tie(self) -> None:
        p, t, _ = frontier_fixture()
        for received, expected in ((112, "INVALIDATED_BEFORE_FILL"), (115, "CLOCK_TIE_UNKNOWN")):
            event = RevisionEvent("call-1", 1, 111, received, "MATERIAL_EDIT")
            r = analyze_revisions(p, t, (Coverage("call-1", 1, 200),), (event,))
            x = next(x for x in r.rows if x.root == "NQ" and x.delay_ms == x.stress_ticks == 0)
            self.assertEqual(x.status, expected)
            self.assertEqual(x.net2, 0 if received == 112 else None)

    def test_future_edits_do_not_rewrite_prior_outcome(self) -> None:
        p, t, _ = frontier_fixture()
        clean = analyze_revisions(p, t, (Coverage("call-1", 0, 250),), ())
        event = RevisionEvent("call-1", 1, 200, 210, "CANCEL")
        later = analyze_revisions(p, t, (Coverage("call-1", 1, 250),), (event,))
        self.assertEqual([x.net2 for x in clean.rows], [x.net2 for x in later.rows])
        self.assertEqual([x.status for x in clean.rows], [x.status for x in later.rows])

    def test_missing_coverage_and_order_fail_closed(self) -> None:
        p, t, _ = frontier_fixture()
        r = analyze_revisions(p, t, (Coverage("call-1", 0, 120),), ())
        self.assertTrue(all(x.net2 is None for x in r.rows))
        with self.assertRaises(ValueError):
            admit_revisions(p, (), ())
        with self.assertRaises(ValueError):
            admit_revisions(p, (Coverage("call-1", 2, 200),),
                            (RevisionEvent("call-1", 2, 111, 112, "CANCEL"),))

    def test_receipt_not_source_time_controls_invalidation(self) -> None:
        p, t, _ = frontier_fixture()
        e = RevisionEvent("call-1", 1, 105, 145, "CANCEL")
        r = analyze_revisions(p, t, (Coverage("call-1", 1, 200),), (e,))
        x = next(x for x in r.rows if x.root == "NQ" and x.stress_ticks == x.delay_ms == 0)
        self.assertEqual((x.entry_ms, x.exit_ms), (115, 155))


class EchoTests(unittest.TestCase):
    def test_common_cohort_and_counterfactual_interaction(self) -> None:
        p, t, fp = frontier_fixture()
        r = analyze_echo(p, analyze_frontier(p, t, fp), EchoPolicy(1000))
        c = next(x for x in r.curves if x.root == "NQ" and x.arm == "IMMEDIATE")
        self.assertEqual(c.common_count, 1)
        a = next(x for x in c.points if x.delay_ms == 20 and x.stress_ticks == 1)
        self.assertEqual(a.common_delay_delta2, -10000)
        self.assertEqual(a.common_cost_delta2, -2000)
        self.assertEqual(a.common_interaction2, 0)
        self.assertEqual(c.first_observed_half_delay_ms, 20)
        self.assertFalse(r.establishes_statistical_decay)

    def test_missing_cell_excludes_from_common_not_pair_denominator(self) -> None:
        p, t, fp = frontier_fixture()
        # A stale or missing delayed entry does not change the zero-delay roster.
        p = replace(p, delays_ms=(0, 20, 80))
        r = analyze_echo(p, analyze_frontier(p, t, fp), EchoPolicy(100))
        c = next(x for x in r.curves if x.root == "NQ" and x.arm == "IMMEDIATE")
        self.assertEqual(c.common_count, 0)
        self.assertIsNone(c.first_observed_half_delay_ms)
        zero = next(x for x in c.points if x.delay_ms == x.stress_ticks == 0)
        self.assertEqual(zero.matched_pairs, 1)
        self.assertIsNone(zero.common_sum2)
        late = next(x for x in c.points if x.delay_ms == 80 and x.stress_ticks == 0)
        assert late.pair_lower is not None and late.pair_upper is not None
        self.assertEqual((late.pair_lower.numerator2, late.pair_upper.numerator2), (-200, 200))

    def test_rehashed_missing_row_rejected(self) -> None:
        p, t, fp = frontier_fixture()
        report = analyze_frontier(p, t, fp)
        rows = report.rows[:-1]
        digest = stable_hash(("apex-frontier-v1", (report.plan_sha256, report.tape_sha256,
                                                  report.policy_sha256, rows)))
        with self.assertRaises(ValueError):
            analyze_echo(p, replace(report, rows=rows, report_sha256=digest), EchoPolicy(100))


class PhantomTests(unittest.TestCase):
    def test_identical_shifted_tape_has_zero_advantage(self) -> None:
        p, t, fp = frontier_fixture()
        result = analyze_phantom(p, (*t, *shifted_tape(t, 200)),
                                 PhantomPolicy((200,), 0, 0, 1000), fp)
        self.assertTrue(all(x.status == "MATCHED" for x in result.rows))
        self.assertTrue(all(c.raw_matched_delta2 == 0 for c in result.cells))
        self.assertTrue(all(x.original_exit_ms == 185 and x.placebo_exit_ms == 385
                            for x in result.rows))
        self.assertFalse(result.randomizes_time)

    def test_overlap_and_missing_remain_in_denominator(self) -> None:
        p, t, fp = frontier_fixture()
        result = analyze_phantom(p, t, PhantomPolicy((20, 200), 0, 0, 1000), fp)
        self.assertTrue(all(r.status == "ORIGINAL_WINDOW_OVERLAP" for r in result.rows
                            if r.offset_ms == 20))
        for cell in result.cells:
            self.assertEqual((cell.eligible, cell.matched, cell.unknown), (1, 0, 1))
            assert cell.lower is not None
            self.assertEqual(cell.lower.numerator2, -2000)

    def test_contamination_from_other_signal(self) -> None:
        p, t, fp = frontier_fixture()
        second = replace(p.signals[0], identity="call-2", event_ms=300, received_ms=310)
        p = replace(p, signals=(*p.signals, second))
        r = analyze_phantom(p, (*t, *shifted_tape(t, 200)),
                            PhantomPolicy((200,), 0, 0, 1000), fp)
        self.assertTrue(all(x.status == "ORIGINAL_WINDOW_OVERLAP" for x in r.rows
                            if x.signal == "call-1"))


class TitanTests(unittest.TestCase):
    def test_single_position_exact_closed_and_drawdown(self) -> None:
        p, t, fp = frontier_fixture()
        r = analyze_titan(p, t, analyze_frontier(p, t, fp), titan_policy())
        self.assertEqual((r.status, r.final_closed2, r.max_active),
                         ("NO_OBSERVED_BREACH", 5200, 1))
        self.assertIsNotNone(r.worst_drawdown2)
        self.assertFalse(r.authorizes_orders)
        breached = analyze_titan(p, t, analyze_frontier(p, t, fp), titan_policy(loss_cents=1))
        self.assertEqual((breached.status, breached.first_breach_ms), ("MODELED_BREACH", 115))

    def test_simultaneous_exposure_capacity_not_reused(self) -> None:
        p, t, fp = frontier_fixture()
        second = replace(p.signals[0], identity="call-2")
        p = replace(p, signals=(*p.signals, second))
        permitted = analyze_titan(p, t, analyze_frontier(p, t, fp), titan_policy())
        self.assertEqual((permitted.max_active, permitted.final_closed2), (2, 10400))
        thin = tuple(replace(q, bid_size=1, ask_size=1) for q in t)
        limited = analyze_titan(p, thin, analyze_frontier(p, thin, fp), titan_policy())
        self.assertEqual(limited.status, "EXECUTION_CAPACITY_UNKNOWN")
        self.assertIsNone(limited.final_closed2)
        denied = analyze_titan(p, t, analyze_frontier(p, t, fp), titan_policy(max_concurrent=1))
        self.assertEqual(denied.status, "CONCURRENT_LIMIT_EXCEEDED")

    def test_missing_path_blocks_portfolio(self) -> None:
        p, t, fp = frontier_fixture()
        clipped = tuple(q for q in t if q.received_ms < 150)
        r = analyze_titan(p, clipped, analyze_frontier(p, clipped, fp), titan_policy())
        self.assertEqual(r.status, "ROSTER_UNKNOWN")
        self.assertEqual(r.unknown, 1)
        self.assertIsNone(r.final_closed2)

    def test_multiple_symbols_require_causal_marks(self) -> None:
        p, t, fp = frontier_fixture()
        contracts = tuple(replace(c, root="ES" if c.root=="NQ" else "MES",
                                  symbol="ESH2027" if c.root=="NQ" else "MESH2027")
                          for c in p.contracts)
        q2 = tuple(replace(q, symbol="ESH2027" if q.symbol.startswith("NQ") else "MESH2027",
                           event_ms=q.event_ms+5, received_ms=q.received_ms+5) for q in t)
        second = replace(p.signals[0], identity="call-2", underlying="SPY",
                         received_ms=115)
        p = replace(p, contracts=(*p.contracts, *contracts), signals=(*p.signals, second))
        tape = (*t, *q2)
        r = analyze_titan(p, tape, analyze_frontier(p, tape, fp), titan_policy(loss_cents=100000))
        self.assertEqual(r.max_active, 2)
        self.assertEqual(r.status, "NO_OBSERVED_BREACH")


class GravityTests(unittest.TestCase):
    def test_strict_cross_index_snapshot_and_future_invariance(self) -> None:
        p, t, fp = frontier_fixture()
        peer_contracts = tuple(replace(c, root="ES" if c.root=="NQ" else "MES",
                                       symbol="ESH2027" if c.root=="NQ" else "MESH2027")
                               for c in p.contracts)
        peer = tuple(replace(q, symbol="ESH2027" if q.symbol.startswith("NQ") else "MESH2027")
                     for q in t)
        p = replace(p, contracts=(*p.contracts, *peer_contracts))
        t = (*t, *peer)
        policy = GravityPolicy(20, 1, 20, 0, 1000)
        r = analyze_gravity(p, t, analyze_frontier(p, t, fp), policy)
        self.assertEqual(r.rows[0].category, "BOTH_ALIGNED")
        self.assertFalse(r.establishes_price_discovery)
        changed = tuple(replace(q, bid=q.bid+100, ask=q.ask+100)
                        if q.received_ms >= 130 and q.symbol.startswith("ES") else q for q in t)
        other = analyze_gravity(p, changed, analyze_frontier(p, changed, fp), policy)
        self.assertEqual(other.rows[0].category, r.rows[0].category)
        self.assertEqual(other.rows[0].peer_return, r.rows[0].peer_return)

    def test_peer_missing_is_not_disagreement(self) -> None:
        p, t, fp = frontier_fixture()
        r = analyze_gravity(p, t, analyze_frontier(p, t, fp),
                            GravityPolicy(20, 1, 20, 0, 1000))
        self.assertEqual(r.rows[0].category, "FEATURE_UNKNOWN")
        self.assertTrue(all(c.unknown == 1 and c.abstained == 0 for c in r.cells))


class Wave3CliTests(unittest.TestCase):
    def test_opt_in_all_four(self) -> None:
        p, t, fp = frontier_fixture()
        pd = dict(asdict(p), schema="scorpion.apex-plan.v1", authority="RESEARCH_ONLY",
                  frontier_policy=asdict(fp), echo_policy={"clip_cents": 1000},
                  phantom_policy={"offsets_ms": [200], "delay_ms": 0, "stress_ticks": 0,
                                  "clip_cents": 1000},
                  titan_policy=asdict(titan_policy()),
                  gravity_policy=asdict(GravityPolicy(20, 1, 20, 0, 1000)),
                  revision_ledger={"coverage": [asdict(Coverage("call-1", 0, 200))],
                                   "events": []})
        td = {"schema": "scorpion.apex-tape.v1", "authority": "RESEARCH_ONLY",
              "quotes": [asdict(q) for q in t]}
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"p", Path(tmp)/"t"
            a.write_text(json.dumps(pd))
            b.write_text(json.dumps(td))
            result = json.loads(_load(a, hashlib.sha256(a.read_bytes()).hexdigest(),
                                      b, hashlib.sha256(b.read_bytes()).hexdigest()))
            for key in ("echo_report", "phantom_report", "titan_report", "revision_report",
                        "gravity_report"):
                self.assertFalse(result[key]["authorizes_orders"])


if __name__ == "__main__":
    unittest.main()
