from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path

from test_apex_frontier import fixture

from scorpion.apex_frontier import analyze_frontier
from scorpion.apex_futures import evaluate
from scorpion.apex_futures_cli import _load
from scorpion.apex_queue import QueuePolicy, TradeCoverage, TradePrint, analyze_queue
from scorpion.apex_strategy_lab import Candidate, LabPolicy, SessionWindow, analyze_lab
from scorpion.apex_transfer import OptionObservation, TransferPolicy, analyze_transfer


def lab_fixture():
    plan, tape, fp = fixture()
    signals = tuple(replace(plan.signals[0], identity=f"call-{i}",
                            event_ms=100+i*1000, received_ms=110+i*1000)
                    for i in range(3))
    quotes = tuple(replace(q, event_ms=q.event_ms+i*1000, received_ms=q.received_ms+i*1000,
                           bid=q.bid-(20 if i < 2 and q.received_ms >= 145 else 0),
                           ask=q.ask-(20 if i < 2 and q.received_ms >= 145 else 0))
                   for i in range(3) for q in tape)
    windows = tuple(SessionWindow(f"session-{i}", "OPEN" if i != 2 else "MIDDAY",
                                  i*1000+1, i*1000+400) for i in range(3))
    candidates = (Candidate("GATE", "MINI", "DISPLACEMENT_GATE", 20),
                  Candidate("MICRO", "MICRO", "IMMEDIATE", 0))
    policy = LabPolicy(1500, 10, 10000, 2, 2, 5000, True, 4)
    return replace(plan, signals=signals), quotes, fp, windows, candidates, policy


def run_lab(plan, tape, fp, windows, candidates, policy):
    return analyze_lab(plan, tape, analyze_frontier(plan, tape, fp), fp,
                       evaluate(plan, tape), windows, candidates, policy)


def options():
    a = OptionObservation("call-1", "QQQ", "qqq-call", "CALL", 60000, 10000,
                          105, 105, 60000, 100, 2000, 500000, 0, 0, 0)
    return a, replace(a, event_ms=175, received_ms=175, spot_cents=60100, premium_cents=150)


def queue_fixture():
    plan, tape, _ = fixture()
    tape = tuple(replace(q, bid=1000, ask=1001, bid_size=2) if q.symbol.startswith("NQ")
                 else replace(q, bid=1000, ask=1001) for q in tape)
    coverage = (TradeCoverage("NQH2027", 90, 190, 3),)
    prints = (TradePrint("NQH2027", 1, 120, 120, 1000, 1, -1),
              TradePrint("NQH2027", 2, 125, 125, 1000, 2, -1),
              TradePrint("NQH2027", 3, 130, 130, 1001, 50, 1))
    return plan, tape, coverage, prints, QueuePolicy(0, 30, 2)


class TransferTests(unittest.TestCase):
    def test_exact_decomposition_and_no_future_feature(self):
        plan, tape, fp = fixture()
        report = analyze_transfer(plan, analyze_frontier(plan, tape, fp), options(),
                                  TransferPolicy(10, 8000, 1000))
        row = report.rows[0]
        self.assertEqual(row.state, "DIRECTION_DOMINANT")
        self.assertEqual(asdict(row.delta), {"numerator": 5000, "denominator": 1})
        self.assertEqual(asdict(row.residual), {"numerator": 0, "denominator": 1})
        self.assertEqual(row.futures_net2, 5200)
        self.assertTrue(report.retrospective_only)
        self.assertFalse(report.authorizes_orders)

    def test_fractional_residual_reconciles(self):
        plan, tape, fp = fixture()
        a, b = options()
        a = replace(a, gamma_ppm_per_dollar=125000, theta_cents_per_day=-33,
                    vega_cents_per_vol_point=4)
        b = replace(b, iv_bps=2100)
        row = analyze_transfer(plan, analyze_frontier(plan, tape, fp), (a, b),
                               TransferPolicy(10, 8000, 1000)).rows[0]
        fields = (row.delta, row.gamma, row.theta, row.vega, row.residual)
        self.assertEqual(sum(Fraction(v.numerator, v.denominator) for v in fields),
                         row.observed_change_cents)
        self.assertEqual(row.state, "MIXED_OR_UNEXPLAINED")

    def test_receipt_ties_and_expiry_unknown(self):
        plan, tape, fp = fixture()
        frontier = analyze_frontier(plan, tape, fp)
        a, b = options()
        for rows in ((a, replace(b, event_ms=180, received_ms=180)),
                     (replace(a, received_ms=110), b),
                     (replace(a, expiry_ms=179), replace(b, expiry_ms=179))):
            result = analyze_transfer(plan, frontier, rows, TransferPolicy(10, 8000, 1000))
            self.assertEqual(result.rows[0].state, "ENDPOINT_UNKNOWN")

    def test_instrument_change_and_duplicate_fail(self):
        plan, tape, fp = fixture()
        a, b = options()
        for rows in ((a, replace(b, instrument="different")), (a, a)):
            with self.assertRaises(ValueError):
                analyze_transfer(plan, analyze_frontier(plan, tape, fp), rows,
                                 TransferPolicy(10, 8000, 1000))

    def test_put_adverse_or_favorable_direction_is_not_sign_error(self):
        plan, tape, fp = fixture()
        plan = replace(plan, signals=(replace(plan.signals[0], side=-1),))
        a, b = options()
        a = replace(a, right="PUT", delta_ppm=-500000)
        b = replace(b, right="PUT", delta_ppm=-500000, spot_cents=59900)
        r = analyze_transfer(plan, analyze_frontier(plan, tape, fp), (a, b),
                             TransferPolicy(10, 8000, 1000)).rows[0]
        self.assertEqual(r.state, "DIRECTION_DOMINANT")


class QueueTests(unittest.TestCase):
    def test_volume_scenarios_and_missing_micro(self):
        args = queue_fixture()
        report = analyze_queue(*args)
        mini, micro = report.rows
        self.assertEqual((mini.state, mini.observed_opposing_volume, mini.displayed_ahead),
                         ("VOLUME_SCENARIOS", 3, 2))
        self.assertEqual((mini.front_scenario_quantity, mini.tail_scenario_quantity), (1, 1))
        self.assertEqual(micro.state, "QUEUE_UNKNOWN")
        self.assertFalse(report.establishes_fill_probability)

    def test_front_and_tail_distinguish_and_cancel_not_volume(self):
        plan, tape, cov, prints, policy = queue_fixture()
        prints = (prints[0], replace(prints[1], quantity=1), prints[2])
        row = analyze_queue(plan, tape, cov, prints, policy).rows[0]
        self.assertEqual((row.front_scenario_quantity, row.tail_scenario_quantity), (1, 0))
        withdrawn = tuple(replace(q, bid_size=0) if q.received_ms == 125 else q for q in tape)
        row = analyze_queue(plan, withdrawn, cov, prints, policy).rows[0]
        self.assertEqual(row.tail_scenario_quantity, 0)

    def test_price_movement_and_gap_unknown(self):
        plan, tape, cov, prints, policy = queue_fixture()
        price = tuple(replace(q, bid=999) if q.received_ms == 125 else q for q in tape)
        gap = tuple(q for q in tape if q.received_ms not in (115, 125, 135))
        for bad in (price, gap):
            self.assertEqual(analyze_queue(plan, bad, cov, prints, policy).rows[0].state,
                             "QUEUE_UNKNOWN")

    def test_sequence_and_coverage_refuse(self):
        plan, tape, cov, prints, policy = queue_fixture()
        for bad in (prints[:-1], (prints[0], replace(prints[1], sequence=3), prints[2])):
            with self.assertRaises(ValueError):
                analyze_queue(plan, tape, cov, bad, policy)

    def test_insertion_and_expiry_ties_not_credited(self):
        plan, tape, cov, prints, policy = queue_fixture()
        prints = (replace(prints[0], event_ms=112, received_ms=112),
                  replace(prints[1], event_ms=142, received_ms=142),
                  replace(prints[2], event_ms=143, received_ms=143))
        row = analyze_queue(plan, tape, cov, prints, policy).rows[0]
        self.assertEqual(row.observed_opposing_volume, 0)


class LabTests(unittest.TestCase):
    def test_train_winner_fails_holdout_without_reselection(self):
        args = lab_fixture()
        report = run_lab(*args)
        self.assertEqual(report.selection.selected, "GATE")
        self.assertEqual(report.holdout_scores[0].candidate_sum2, 0)
        self.assertEqual(report.holdout_scores[0].baseline_sum2, 5200)
        self.assertEqual(report.holdout_scores[0].lower.numerator2, -5200)
        self.assertEqual(len(report.capital), 4)
        self.assertFalse(report.authorizes_promotion)
        plan, tape, fp, windows, candidates, policy = args
        changed = tuple(replace(q, bid=q.bid-20, ask=q.ask-20)
                        if q.received_ms >= 2145 else q for q in tape)
        other = run_lab(plan, changed, fp, windows, candidates, policy)
        self.assertEqual(other.selection, report.selection)
        self.assertGreater(other.holdout_scores[0].lower.numerator2, 0)

    def test_missing_session_keeps_roster_and_blocks_selection(self):
        plan, tape, fp, windows, candidates, policy = lab_fixture()
        r = run_lab(plan, tape, fp, windows[1:], candidates, policy)
        self.assertIsNone(r.selection.selected)
        score = next(s for s in r.selection.train_scores if s.candidate == "GATE")
        self.assertEqual((score.eligible, score.matched, score.matched_sessions), (2, 1, 1))
        self.assertEqual(r.regime_scores[0].partition in ("HOLDOUT", "TRAIN"), True)

    def test_embargo_purges_crossing_path_and_session_overlap(self):
        plan, tape, fp, windows, candidates, policy = lab_fixture()
        r = run_lab(plan, tape, fp, windows, candidates, replace(policy, split_ms=1250))
        self.assertEqual(r.memberships[1].partition, "PURGED")
        # One session ID spanning both partitions may not count as independent.
        both = (SessionWindow("shared", "OPEN", 1, 1400),
                SessionWindow("shared", "MIDDAY", 2001, 2400))
        r = run_lab(plan, tape, fp, both, candidates, policy)
        self.assertTrue(all(m.partition == "PURGED" for m in r.memberships))
        self.assertIsNone(r.selection.selected)

    def test_regret_genealogy_and_exit_results(self):
        r = run_lab(*lab_fixture())
        result = next(v for v in r.regret if v.signal == "call-2" and v.stress_ticks == 0)
        self.assertEqual((result.observed_best, result.hindsight_gap2), ("BASE", 5200))
        gene = next(v for v in r.genealogy if v.partition == "TRAIN" and v.stress_ticks == 0
                    and v.left == "BASE" and v.right == "GATE")
        self.assertEqual((gene.eligible, gene.common), (2, 2))
        self.assertEqual(gene.variance_right_numerator, 0)
        self.assertTrue(any(v.root == "MNQ" and v.policy == "SPLIT_TRAIL" for v in r.exit_contrasts))
        self.assertFalse(any(v.root == "NQ" and v.policy.startswith("SPLIT")
                             for v in r.exit_contrasts))

    def test_missing_quote_unknown_regret_and_capital(self):
        plan, tape, fp, windows, candidates, policy = lab_fixture()
        tape = tuple(q for q in tape if q.received_ms < 2000)
        r = run_lab(plan, tape, fp, windows, candidates, policy)
        self.assertEqual(r.selection.selected, "GATE")
        self.assertIsNone(next(x for x in r.regret if x.signal == "call-2").hindsight_gap2)
        self.assertTrue(all(x.status == "ROSTER_UNKNOWN" for x in r.capital))

    def test_train_capital_constraint_disqualifies_profitable_relative_candidate(self):
        plan, tape, fp, windows, _, policy = lab_fixture()
        plan = replace(plan, contracts=tuple(replace(c, fee_cents=1) if c.root == "MNQ" else c
                                             for c in plan.contracts))
        candidates = (Candidate("CHEAP_MICRO", "MICRO", "IMMEDIATE", 0),)
        loose = run_lab(plan, tape, fp, windows, candidates, replace(policy, loss_cents=100000))
        self.assertEqual(loose.selection.selected, "CHEAP_MICRO")
        strict = run_lab(plan, tape, fp, windows, candidates, replace(policy, loss_cents=1))
        self.assertIsNone(strict.selection.selected)
        self.assertTrue(all(s.lower.numerator2 > 0 for s in strict.selection.train_scores))
        self.assertTrue(any(c.candidate == "CHEAP_MICRO" and c.status == "MODELED_BREACH"
                            for c in strict.training_capital))

    def test_duplicate_candidate_and_session_reuse_refused(self):
        plan, tape, fp, windows, candidates, policy = lab_fixture()
        for bad_windows, bad_candidates in (
            (windows, (*candidates, replace(candidates[0], name="COPY"))),
            ((*windows[:2], replace(windows[2], session=windows[0].session)), candidates),
        ):
            with self.assertRaises(ValueError):
                run_lab(plan, tape, fp, bad_windows, bad_candidates, policy)

    def test_cli_three_optins(self):
        plan, tape, fp, windows, candidates, policy = lab_fixture()
        data = dict(asdict(plan), schema="scorpion.apex-plan.v1", authority="RESEARCH_ONLY",
                    frontier_policy=asdict(fp),
                    strategy_lab={"policy": asdict(policy), "windows": [asdict(w) for w in windows],
                                  "candidates": [asdict(c) for c in candidates]},
                    option_transfer={"policy": asdict(TransferPolicy(10, 8000, 1000)),
                                     "observations": [asdict(x) for x in options()]},
                    queue_study={"policy": asdict(QueuePolicy(0, 30, 2)),
                                 "coverage": [], "prints": []})
        with tempfile.TemporaryDirectory() as d:
            p, t = Path(d)/"plan", Path(d)/"tape"
            p.write_text(json.dumps(data))
            t.write_text(json.dumps({"schema": "scorpion.apex-tape.v1", "authority": "RESEARCH_ONLY",
                                     "quotes": [asdict(q) for q in tape]}))
            result = json.loads(_load(p, hashlib.sha256(p.read_bytes()).hexdigest(),
                                      t, hashlib.sha256(t.read_bytes()).hexdigest()))
        self.assertEqual(result["strategy_lab"]["selection"]["selected"], "GATE")
        self.assertEqual(len(result["option_transfer"]["rows"]), 3)
        self.assertEqual(len(result["queue_study"]["rows"]), 6)


if __name__ == "__main__":
    unittest.main()
