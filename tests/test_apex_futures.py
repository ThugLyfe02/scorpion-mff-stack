from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from scorpion.apex_entry_lab import EntryPlan, entry_diagnostics
from scorpion.apex_funded import Barrier, survival
from scorpion.apex_futures import Contract, Plan, Quote, Signal, evaluate, resolve
from scorpion.apex_futures_cli import _load


def fixture() -> tuple[Plan, tuple[Quote, ...]]:
    contracts = (
        Contract("NQ", "NQH2027", 1, 10000, 200),
        Contract("MNQ", "MNQH2027", 1, 10000, 50),
    )
    plan = Plan((Signal("call-1", "QQQ", 1, "DIRECTIONAL", 100, 101),), contracts,
                (0, 20), (0, 1), 50, 20, 5, 20, 30, 5, 4)
    quotes = tuple(
        Quote(c.symbol, t, t, 1000 + change, 1001 + change, 30, 30)
        for c in contracts
        for t, change in [(110, 0), (120, 8), (130, 12), (140, 9),
                          (150, 5), (160, 3), (170, 2), (180, 4), (190, 3)]
    )
    return plan, quotes


class ApexTests(unittest.TestCase):
    def test_matched_granularity_and_fill_lag(self) -> None:
        plan, tape = fixture()
        report = evaluate(plan, tape)
        self.assertEqual(len(report.outcomes), 32)
        self.assertFalse(report.authorizes_orders)
        self.assertEqual(report, evaluate(plan, tape))
        rows = {(v.root, v.policy): v for v in report.outcomes
                if v.delay_ms == v.stress_ticks == 0}
        mini, micro = rows["NQ", "HOLD"], rows["MNQ", "HOLD"]
        self.assertEqual(mini.net_cents, 100)
        self.assertEqual(micro.net_cents, -500)
        partial = rows["MNQ", "SPLIT"]
        assert partial.entry is not None
        self.assertEqual(partial.entry.received_ms, 110)
        self.assertEqual(partial.exits[0].received_ms, 130)
        self.assertEqual(partial.exits[0].quantity, 5)
        self.assertEqual(partial.exits[-1].quantity, 5)
        self.assertEqual(partial.net_cents, 2000)
        self.assertEqual(rows["NQ", "SPLIT"].status, "INAPPLICABLE_GRANULARITY")
        self.assertEqual(rows["MNQ", "SPLIT_TRAIL"].exits[-1].reason, "TRAIL")

    def test_no_directional_translation_for_volatility(self) -> None:
        plan, tape = fixture()
        result = evaluate(replace(plan, signals=(replace(plan.signals[0], kind="VOLATILITY"),)),
                          tape)
        self.assertTrue(all(r.status == "NON_DIRECTIONAL" for r in result.outcomes))
        self.assertTrue(all(r.planned == 1 and r.net_cents is None for r in result.comparisons))

    def test_roll_and_continuous_contract_rejected(self) -> None:
        plan, _ = fixture()
        contracts = (plan.contracts[0], replace(plan.contracts[1], symbol="MNQM2027"))
        self.assertIsNone(resolve(replace(plan, contracts=contracts), plan.signals[0], 0))
        contracts = tuple(replace(c, end_ms=170) for c in plan.contracts)
        self.assertIsNone(resolve(replace(plan, contracts=contracts), plan.signals[0], 0))
        with self.assertRaises(ValueError):
            replace(plan.contracts[0], symbol="NQ1!")
        with self.assertRaises(ValueError):
            replace(plan, contracts=(*plan.contracts, replace(plan.contracts[0],
                                                               symbol="NQM2027")))

    def test_no_lookahead_and_incomplete_paths(self) -> None:
        plan, tape = fixture()
        before = Quote("NQH2027", 99, 105, 1000, 1001, 30, 30)
        report = evaluate(plan, (before, *tape))
        base = next(r for r in report.outcomes if r.root == "NQ" and r.policy == "HOLD"
                    and r.delay_ms == r.stress_ticks == 0)
        assert base.entry is not None
        self.assertEqual(base.entry.received_ms, 110)
        truncated = evaluate(plan, tuple(q for q in tape if q.received_ms < 150))
        self.assertTrue(any(r.status == "PATH_UNAVAILABLE" for r in truncated.outcomes))
        self.assertTrue(all(c.planned == 1 for c in truncated.comparisons))
        with self.assertRaises(ValueError):
            evaluate(plan, (tape[0], *tape))

    def test_insufficient_size_and_stale_data(self) -> None:
        plan, tape = fixture()
        restricted = tuple(replace(q, ask_size=1) if q.symbol.startswith("MNQ") else q
                           for q in tape)
        result = evaluate(plan, restricted)
        self.assertTrue(all(r.net_cents is None for r in result.outcomes if r.root == "MNQ"))
        stale = tuple(replace(q, event_ms=q.event_ms-8) for q in tape)
        self.assertTrue(all(r.net_cents is None for r in evaluate(plan, stale).outcomes))

    def test_delay_and_cost_comparison_has_matched_denominator(self) -> None:
        plan, tape = fixture()
        report = evaluate(plan, tape)
        row = next(c for c in report.comparisons if c.root == "NQ" and c.policy == "HOLD"
                   and c.delay_ms == 0 and c.stress_ticks == 1)
        self.assertEqual(row.zero_stress_matched, 1)
        self.assertEqual(row.stress_delta_cents, -1000)
        self.assertEqual(row.matched, 1)
        self.assertEqual(row.zero_delay_matched, 1)

    def test_barrier_stops_and_missing_blocks(self) -> None:
        plan, tape = fixture()
        rows = evaluate(plan, tape).outcomes
        row = next(r for r in rows if r.root == "MNQ" and r.policy == "HOLD"
                   and r.delay_ms == r.stress_ticks == 0)
        self.assertEqual(survival((row,), Barrier(1, 2000, False)).status, "MODELED_BREACH")
        self.assertEqual(survival((replace(row, status="PATH_UNAVAILABLE"),),
                                  Barrier(2000, 2000, False)).status, "UNKNOWN")
        with self.assertRaises(ValueError):
            survival((row, replace(row, signal="next")), Barrier(100000, 100000, True))

    def test_short_and_sp500_contracts(self) -> None:
        plan, tape = fixture()
        contracts = (Contract("ES", "ESH2027", 1, 10000, 200),
                     Contract("MES", "MESH2027", 1, 10000, 50))
        plan = replace(plan, contracts=contracts,
                       signals=(replace(plan.signals[0], underlying="SPY", side=-1),))
        quotes = tuple(replace(q, symbol="MESH2027" if q.symbol.startswith("M") else "ESH2027",
                               bid=2000-q.ask, ask=2000-q.bid) for q in tape)
        rows = evaluate(plan, quotes).outcomes
        result = next(r for r in rows if r.root == "ES" and r.policy == "HOLD"
                      and r.delay_ms == r.stress_ticks == 0)
        self.assertEqual(result.net_cents, 850)

    def test_cli_pins_and_strict_json(self) -> None:
        plan, tape = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"plan.json", Path(tmp)/"tape.json"
            a.write_text(json.dumps({"schema": "scorpion.apex-plan.v1",
                                    "authority": "RESEARCH_ONLY", **asdict(plan)}))
            b.write_text(json.dumps({"schema": "scorpion.apex-tape.v1",
                                    "authority": "RESEARCH_ONLY",
                                    "quotes": [asdict(q) for q in tape]}))
            pin_a, pin_b = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (a, b)]
            report = json.loads(_load(a, pin_a, b, pin_b))
            self.assertFalse(report["report"]["authorizes_promotion"])
            self.assertEqual(report["source_plan_sha256"], pin_a)
            with self.assertRaises(ValueError):
                _load(a, "0"*64, b, pin_b)
            b.write_text('{"schema":"a","schema":"b"}')
            with self.assertRaises(ValueError):
                _load(a, pin_a, b, hashlib.sha256(b.read_bytes()).hexdigest())

    def test_entry_filter_only_uses_predecision_quotes(self) -> None:
        plan, tape = fixture()
        before = tuple(Quote(c.symbol, 100, 100, 999, 1001, 30, 30)
                       for c in plan.contracts)
        tape = (*before, *tape)
        gate = EntryPlan(10, 1, 10, 500, 2)
        report = evaluate(plan, tape)
        lab = entry_diagnostics(plan, tape, report, gate)
        cell = next(c for c in lab.cells if c.root == "NQ" and c.gate == "SPREAD_DEPTH"
                    and c.delay_ms == c.stress_ticks == 0)
        self.assertEqual((cell.abstained, cell.matched, cell.matched_delta_cents), (1, 1, -100))
        self.assertEqual(lab, entry_diagnostics(plan, tape, report, gate))
        changed = tuple(replace(q, bid_size=1) if q.received_ms > 101 else q for q in tape)
        other = entry_diagnostics(plan, changed, evaluate(plan, changed), gate)
        same = next(c for c in other.cells if c.root == "NQ" and c.gate == "SPREAD_DEPTH"
                    and c.delay_ms == c.stress_ticks == 0)
        self.assertEqual((cell.admitted, cell.abstained), (same.admitted, same.abstained))
        with self.assertRaises(ValueError):
            entry_diagnostics(plan, changed, report, gate)

    def test_exit_effect_separated_from_micro_contract_cost(self) -> None:
        plan, tape = fixture()
        report = evaluate(plan, tape)
        row = next(c for c in report.comparisons if c.root == "MNQ" and c.policy == "SPLIT"
                   and c.delay_ms == c.stress_ticks == 0)
        self.assertEqual(row.same_root_hold_matched, 1)
        self.assertEqual(row.exit_policy_delta_cents, 2500)
        self.assertEqual(row.paired_delta_cents, 1900)

    def test_stop_is_not_a_fill_at_trigger_price(self) -> None:
        plan, tape = fixture()
        changed = tuple(replace(q, bid=950, ask=951) if q.received_ms == 120 else
                        replace(q, bid=930, ask=931) if q.received_ms == 130 else q
                        for q in tape)
        report = evaluate(plan, changed)
        row = next(r for r in report.outcomes if r.root == "NQ" and r.policy == "HOLD"
                   and r.delay_ms == r.stress_ticks == 0)
        self.assertEqual(row.exits[0].reason, "STOP")
        self.assertEqual(row.exits[0].ticks, 930)
        self.assertEqual(row.net_cents, -35900)

    def test_quote_gap_is_not_a_profitable_exit(self) -> None:
        plan, tape = fixture()
        changed = tuple(q for q in tape if not 120 <= q.received_ms <= 140)
        report = evaluate(plan, changed)
        self.assertTrue(all(r.net_cents is None for r in report.outcomes if r.delay_ms == 0))
        self.assertTrue(all(c.modeled == 0 for c in report.comparisons if c.delay_ms == 0))

    def test_invalid_types_and_quote_bounds(self) -> None:
        plan, tape = fixture()
        with self.assertRaises(ValueError):
            replace(plan.signals[0], side=True)
        with self.assertRaises(ValueError):
            replace(tape[0], ask=tape[0].bid)
        with self.assertRaises(ValueError):
            replace(plan, delays_ms=(0, 0))
        with self.assertRaises(ValueError):
            evaluate(plan, (replace(tape[0], symbol="NQM2027"),))


if __name__ == "__main__":
    unittest.main()
