from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from scorpion.apex_evidence_envelope import EnvelopePolicy, evaluate_envelope
from scorpion.apex_frontier import FrontierPolicy, FrontierReport, FrontierRow, analyze_frontier
from scorpion.apex_futures import Contract, Plan, Quote, Signal, evaluate, replay
from scorpion.apex_futures_cli import _load
from scorpion.provenance import stable_hash


def fixture() -> tuple[Plan, tuple[Quote, ...], FrontierPolicy]:
    contracts = (Contract("NQ", "NQH2027", 1, 300_000_000, 200),
                 Contract("MNQ", "MNQH2027", 1, 300_000_000, 50))
    signal = Signal("call-1", "QQQ", 1, "DIRECTIONAL", 100, 110)
    plan = Plan((signal,), contracts, (0, 20), (0, 1), 70, 20, 10, 20, 30, 5, 4)
    changes = [(95, 0), (105, 0), (115, 1), (125, 10), (135, 11), (145, 2),
               (155, 3), (165, 6), (175, 7), (185, 8), (195, 9)]
    quotes = tuple(Quote(c.symbol, t, t, 1000 + change, 1001 + change, 30, 30)
                   for c in contracts for t, change in changes)
    return plan, quotes, FrontierPolicy(3, 30, 3)


def find(report: FrontierReport, arm: str, delay: int = 0,
         stress: int = 0, root: str = "NQ") -> FrontierRow:
    return next(row for row in report.rows if (row.root, row.arm, row.delay_ms,
                                                row.stress_ticks) == (root, arm, delay, stress))


class FrontierTests(unittest.TestCase):
    def test_same_endpoint_and_no_lookahead(self) -> None:
        plan, tape, policy = fixture()
        report = analyze_frontier(plan, tape, policy)
        self.assertEqual(len(report.rows), 32)
        base, delayed = find(report, "IMMEDIATE"), find(report, "IMMEDIATE", 20)
        self.assertEqual((base.entry_ms, delayed.entry_ms), (115, 135))
        self.assertEqual((base.exit_ms, delayed.exit_ms), (185, 185))
        self.assertEqual(base.fixed_end_ms, 180)
        self.assertEqual(report, analyze_frontier(plan, tape, policy))
        self.assertFalse(report.authorizes_orders)
        self.assertFalse(report.authorizes_promotion)

    def test_displacement_gate_and_retracement(self) -> None:
        plan, tape, policy = fixture()
        report = analyze_frontier(plan, tape, policy)
        gate, retrace = find(report, "DISPLACEMENT_GATE", 20), find(report, "RETRACE", 20)
        self.assertEqual(gate.status, "ABSTAIN")
        self.assertEqual(gate.net2, 0)
        self.assertEqual(gate.displacement_half_ticks, 20)
        self.assertEqual((retrace.decision_ms, retrace.entry_ms, retrace.exit_ms),
                         (145, 155, 185))
        self.assertEqual(retrace.status, "MODELED")
        # Changing future values cannot change a decision at the cutoff.
        mutated = tuple(replace(q, bid=q.bid + 30, ask=q.ask + 30)
                        if q.received_ms > 130 else q for q in tape)
        other = find(analyze_frontier(plan, mutated, policy), "DISPLACEMENT_GATE", 20)
        self.assertEqual(gate, other)

    def test_no_retrace_is_observed_abstention_not_missing(self) -> None:
        plan, tape, policy = fixture()
        no_retrace = tuple(replace(q, bid=q.bid + 30, ask=q.ask + 30)
                           if q.received_ms >= 135 else q for q in tape)
        row = find(analyze_frontier(plan, no_retrace, policy), "RETRACE", 20)
        self.assertEqual(row.status, "ABSTAIN")
        truncated = tuple(q for q in no_retrace if q.received_ms < 155)
        row = find(analyze_frontier(plan, truncated, policy), "RETRACE", 20)
        self.assertEqual(row.status, "WAIT_UNKNOWN")
        self.assertIsNone(row.net2)

    def test_exact_cost_attribution_and_reverse(self) -> None:
        plan, tape, policy = fixture()
        report = analyze_frontier(plan, tape, policy)
        row = find(report, "IMMEDIATE")
        reverse = find(report, "REVERSE")
        assert row.economics is not None and reverse.economics is not None
        e = row.economics
        self.assertEqual(e.entry_to_exit_mid2, 7000)
        self.assertEqual(e.entry_crossing2, 500)
        self.assertEqual(e.exit_crossing2, 500)
        self.assertEqual(e.fees2, 800)
        self.assertEqual(e.net2, 5200)
        self.assertEqual(reverse.economics.entry_to_exit_mid2, -7000)
        self.assertEqual(reverse.net2, -8800)
        stressed = find(report, "IMMEDIATE", stress=1)
        self.assertEqual(stressed.net2, 3200)
        self.assertEqual(e.net2, e.entry_to_exit_mid2-e.entry_crossing2-e.exit_crossing2-e.fees2)
        self.assertEqual(e.receipt_to_entry2, 1000)
        self.assertEqual(e.source_to_receipt2, 0)

    def test_asymmetric_micro_fees(self) -> None:
        plan, tape, policy = fixture()
        r = analyze_frontier(plan, tape, policy)
        self.assertEqual(find(r, "IMMEDIATE", root="MNQ").net2, 4000)
        self.assertEqual(find(r, "IMMEDIATE").net2, 5200)

    def test_strict_snapshot_tie_and_missing_source(self) -> None:
        plan, tape, policy = fixture()
        # An equal-time quote cannot establish a feature at the cutoff.
        no_pre = tuple(q for q in tape if q.received_ms > 110)
        r = analyze_frontier(plan, no_pre, policy)
        self.assertEqual(find(r, "DISPLACEMENT_GATE").status, "FEATURE_UNKNOWN")
        row = find(r, "IMMEDIATE")
        assert row.economics is not None
        self.assertIsNone(row.economics.source_to_receipt2)
        self.assertIsNone(row.economics.receipt_to_entry2)
        tie = tuple(Quote(c.symbol, 110, 110, 2000, 2001, 30, 30)
                    for c in plan.contracts)
        with_tie = tuple(sorted((*tape, *tie), key=lambda q: (q.symbol, q.received_ms)))
        actual = find(analyze_frontier(plan, with_tie, policy), "DISPLACEMENT_GATE")
        self.assertEqual(actual.displacement_half_ticks, 0)

    def test_gap_and_withdrawal_and_roll(self) -> None:
        plan, tape, policy = fixture()
        removed = tuple(q for q in tape if not 130 <= q.received_ms <= 160)
        self.assertEqual(find(analyze_frontier(plan, removed, policy), "IMMEDIATE").status,
                         "PATH_UNKNOWN")
        withdraw = tuple(replace(q, bid_size=0) if q.received_ms == 145 else q for q in tape)
        self.assertEqual(find(analyze_frontier(plan, withdraw, policy), "IMMEDIATE").status,
                         "PATH_UNKNOWN")
        bad = replace(plan, contracts=(plan.contracts[0],
                                      replace(plan.contracts[1], symbol="MNQM2027")))
        self.assertEqual(find(analyze_frontier(bad, (), policy), "IMMEDIATE").status,
                         "ROLL_UNKNOWN")
        with self.assertRaises(ValueError):
            analyze_frontier(plan, (tape[0], *tape), policy)

    def test_envelope_exact_missingness_and_concentration(self) -> None:
        plan, tape, policy = fixture()
        shift = 86_400_000
        second = replace(plan.signals[0], identity="call-2", event_ms=100+shift,
                         received_ms=110+shift)
        plan = replace(plan, signals=(*plan.signals, second))
        # First day matched, second day wholly missing; cannot invent a zero return.
        report = analyze_frontier(plan, tape, policy)
        envelope = evaluate_envelope(plan, report, EnvelopePolicy(10000, 2))
        cell = next(x for x in envelope.contrasts if x.root == "NQ" and x.arm == "REVERSE"
                    and x.comparator == "THESIS_MINUS_REVERSE" and x.delay_ms == x.stress_ticks == 0)
        self.assertEqual((cell.eligible, cell.matched, cell.unknown), (2, 1, 1))
        assert cell.lower is not None and cell.upper is not None
        self.assertEqual((cell.lower.numerator2, cell.upper.numerator2), (-6000, 34000))
        self.assertEqual(cell.lower.denominator, 2)
        self.assertEqual(cell.disposition, "INSUFFICIENT_MATCHED_DAYS")
        self.assertFalse(envelope.is_statistical_inference)
        copy = tuple(replace(q, event_ms=q.event_ms+shift, received_ms=q.received_ms+shift)
                     for q in tape)
        good = evaluate_envelope(plan, analyze_frontier(plan, (*tape, *copy), policy),
                                 EnvelopePolicy(10000, 2))
        other = next(x for x in good.contrasts if x.root == "NQ" and x.arm == "REVERSE"
                     and x.comparator == "THESIS_MINUS_REVERSE"
                     and x.delay_ms == x.stress_ticks == 0)
        self.assertEqual(other.disposition, "POSITIVE_CLIPPED_DESCRIPTIVE_LOWER")
        assert other.worst_leave_day_out_lower is not None
        self.assertEqual(other.worst_leave_day_out_lower.numerator2, 14000)

    def test_rehashed_incomplete_roster_rejected(self) -> None:
        plan, tape, policy = fixture()
        report = analyze_frontier(plan, tape, policy)
        rows = report.rows[:-1]
        digest = stable_hash(("apex-frontier-v1", (report.plan_sha256, report.tape_sha256,
                                                  report.policy_sha256, rows)))
        with self.assertRaises(ValueError):
            evaluate_envelope(plan, replace(report, rows=rows, report_sha256=digest),
                              EnvelopePolicy(1000, 2))

    def test_indexed_replay_equivalent_to_full_tape(self) -> None:
        plan, tape, _ = fixture()
        extra = tuple(Quote(c.symbol, t, t, 1010, 1011, 30, 30)
                      for c in plan.contracts for t in range(200, 500))
        tape = (*tape, *extra)
        report = evaluate(plan, tape)
        for row in report.outcomes:
            c = next(c for c in plan.contracts if c.root == row.root)
            full = replay(plan, plan.signals[0], c, tuple(q for q in tape if q.symbol == c.symbol),
                          row.policy, row.delay_ms, row.stress_ticks)
            self.assertEqual(row, full)

    def test_indexed_window_does_not_charge_irrelevant_history_per_signal(self) -> None:
        plan, tape, policy = fixture()
        plan = replace(plan, signals=tuple(replace(plan.signals[0], identity=f"call-{i}")
                                           for i in range(80)))
        extra = tuple(Quote(c.symbol, t, t, 1010, 1011, 30, 30)
                      for c in plan.contracts for t in range(200, 3500))
        tape = (*tape, *extra)
        # Former global len(tape)*cells limiter would reject this work.
        self.assertGreater(len(tape)*len(plan.signals)*len(plan.delays_ms)
                           *len(plan.stress_ticks), 2_000_000)
        report = evaluate(plan, tape)
        self.assertEqual(len(report.outcomes), 2560)
        self.assertEqual(len(analyze_frontier(plan, tape, policy).rows), 2560)

    def test_cli_opt_in_and_pin(self) -> None:
        plan, tape, policy = fixture()
        data = dict(asdict(plan), schema="scorpion.apex-plan.v1", authority="RESEARCH_ONLY",
                    frontier_policy=asdict(policy), envelope_policy=asdict(EnvelopePolicy(500, 2)))
        tape_data = {"schema": "scorpion.apex-tape.v1", "authority": "RESEARCH_ONLY",
                     "quotes": [asdict(q) for q in tape]}
        with tempfile.TemporaryDirectory() as d:
            p, t = Path(d)/"p", Path(d)/"t"
            p.write_text(json.dumps(data))
            t.write_text(json.dumps(tape_data))
            pp = hashlib.sha256(p.read_bytes()).hexdigest()
            tp = hashlib.sha256(t.read_bytes()).hexdigest()
            result = json.loads(_load(p, pp, t, tp))
            self.assertEqual(len(result["frontier_report"]["rows"]), 32)
            self.assertFalse(result["evidence_envelope"]["authorizes_orders"])


if __name__ == "__main__":
    unittest.main()
