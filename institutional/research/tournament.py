"""Deterministic, causally delayed, non-overlapping quote research tournament.

Every candidate uses the exact same opportunity blocks. The selection partition
is never reused as holdout. Outcomes are modeled top-of-book, not broker fills.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, asdict

from institutional.evidence import digest
from .contracts import finite_number, integer, identifier, NS_MAX
from .replay import Replay, simulate_fill


@dataclass(frozen=True)
class Candidate:
    name: str
    lookback: int
    threshold_bps: float
    family: str

    def validate(self):
        identifier(self.name)
        integer(self.lookback, 1, 100)
        finite_number(self.threshold_bps, 0, 10000)
        if self.family not in {"momentum", "reversion", "always_long", "abstain"}:
            raise ValueError("unknown research family")
        return self


@dataclass(frozen=True)
class Protocol:
    start_ns: int
    split_ns: int
    end_ns: int
    grid_ns: int
    max_age_ns: int
    quantity: int
    fee_per_unit: float
    latency_ns: int
    min_train_trades: int
    max_trials: int = 1000

    def validate(self):
        integer(self.start_ns, 1, NS_MAX-2)
        integer(self.split_ns, self.start_ns+1, NS_MAX-1)
        integer(self.end_ns, self.split_ns+1, NS_MAX)
        integer(self.grid_ns, 1, NS_MAX)
        integer(self.max_age_ns, 1, NS_MAX)
        integer(self.quantity, 1, 1_000_000)
        finite_number(self.fee_per_unit, 0, 10000)
        integer(self.latency_ns, 1, self.grid_ns)
        integer(self.min_train_trades, 1, 10000)
        integer(self.max_trials, 1, 10000)
        if (self.split_ns-self.start_ns) % self.grid_ns or (self.end_ns-self.split_ns) % self.grid_ns:
            raise ValueError("partition boundaries must align to grid")
        if (self.end_ns-self.start_ns)//self.grid_ns > 100_000:
            raise ValueError("grid budget")
        return self


def generate_candidates(lookbacks, thresholds):
    """Explicit finite search space; not a claim of profitable strategies."""
    result = []
    for family in ("momentum", "reversion"):
        for lookback in lookbacks:
            for threshold in thresholds:
                value = Candidate(f"{family}-{len(result):05}", lookback, threshold, family).validate()
                result.append(value)
                if len(result) > 10000:
                    raise ValueError("candidate budget")
    return tuple(result)


def direction(candidate, history):
    if candidate.family == "abstain":
        return 0
    if candidate.family == "always_long":
        return 1
    if len(history) <= candidate.lookback:
        return 0
    change = (history[-1]/history[-1-candidate.lookback]-1)*10000
    direction = 1 if change > candidate.threshold_bps else -1 if change < -candidate.threshold_bps else 0
    return direction if candidate.family == "momentum" else -direction


def opportunities(rows, stream, protocol, begin, end, lookback, *, exit_grids=1):
    """Precompute disjoint signal/entry/exit opportunities in a single chronological pass."""
    integer(exit_grids, 1, 2)
    if exit_grids == 2 and protocol.latency_ns >= protocol.grid_ns:
        raise ValueError("alternative exit must fit within disjoint opportunity")
    replay = Replay(rows)
    history = []
    cases = []
    # Each case occupies [decision, decision+2*grid], no overlapping positions.
    # Do not seed the holdout from previously selected training cases.
    for decision in range(begin, end-3*protocol.grid_ns+1, 3*protocol.grid_ns):
        replay.advance(decision)
        signal_book = replay.quote(stream, max_age_ns=protocol.max_age_ns)
        if signal_book.quote is None:
            history = []
        else:
            history.append(signal_book.quote.midpoint)
            history = history[-lookback-1:]
        signal = tuple(history)
        replay.advance(decision+protocol.latency_ns)
        entry_buy = simulate_fill(replay, stream, "BUY", protocol.quantity, decision, protocol.max_age_ns)
        entry_sell = simulate_fill(replay, stream, "SELL", protocol.quantity, decision, protocol.max_age_ns)
        exit_decision = decision+exit_grids*protocol.grid_ns
        replay.advance(exit_decision)
        replay.advance(exit_decision+protocol.latency_ns)
        exit_buy = simulate_fill(replay, stream, "BUY", protocol.quantity, exit_decision, protocol.max_age_ns)
        exit_sell = simulate_fill(replay, stream, "SELL", protocol.quantity, exit_decision, protocol.max_age_ns)
        paths = {}
        for side, entry, exit_ in ((1, entry_buy, exit_sell), (-1, entry_sell, exit_buy)):
            if signal and entry and exit_:
                gross = side*(exit_.price_nano-entry.price_nano)*protocol.quantity/1e9
                paths[side] = (gross, entry.observation, exit_.observation)
        cases.append((decision, signal, paths))
    return tuple(cases)


def score(candidate, cases, protocol, fee_multiplier):
    fee = 2*protocol.quantity*protocol.fee_per_unit*fee_multiplier
    outcomes = []
    selected, unfilled = 0, 0
    for decision, history, paths in cases:
        signal = direction(candidate, history) if history else 0
        if signal:
            selected += 1
            if signal not in paths:
                unfilled += 1
                outcomes.append({"decision_ns": decision, "state": "unresolved", "pnl": None})
                continue
            gross, entry, exit_ = paths[signal]
            outcomes.append({"decision_ns": decision, "state": "modeled-round-trip", "pnl": gross-fee,
                             "entry": entry, "exit": exit_})
        else:
            outcomes.append({"decision_ns": decision, "state": "abstain", "pnl": 0.})
    realized = [r["pnl"] for r in outcomes if r["pnl"] is not None]
    cumulative = high = drawdown = 0.
    for pnl in realized:
        cumulative += pnl
        high = max(high, cumulative)
        drawdown = max(drawdown, high-cumulative)
    return {"name": candidate.name, "cases": len(cases), "signals": selected, "unresolved": unfilled,
            "round_trips": selected-unfilled, "net_usd": math.fsum(realized) if not unfilled else None,
            "partial_observed_net_usd": math.fsum(realized),
            "observed_drawdown_usd": drawdown, "outcome_digest": digest(outcomes)}, tuple(outcomes)


def tournament(rows, stream, candidates, protocol):
    protocol.validate()
    candidates = tuple(c.validate() for c in candidates)
    if not 1 <= len(candidates) <= protocol.max_trials or len({c.name for c in candidates}) != len(candidates):
        raise ValueError("trial budget/identity")
    if any(c.family in {"always_long", "abstain"} for c in candidates):
        raise ValueError("controls reserved")
    if len(candidates)*((protocol.end_ns-protocol.start_ns)//protocol.grid_ns) > 5_000_000:
        raise ValueError("research compute budget")
    max_history = max(c.lookback for c in candidates)
    train = opportunities(rows, stream, protocol, protocol.start_ns, protocol.split_ns, max_history)
    board, matrix = [], {}
    for c in candidates:
        metrics, outcomes = score(c, train, protocol, 3)
        board.append(metrics)
        matrix[c.name] = [row["pnl"] for row in outcomes]
    from .qualification_stats import familywise_training
    diagnostics = familywise_training(matrix, block_size=3) if train else {
        "status":"WITHHELD_EMPTY_TRAINING","adjusted_p_values":None,"execution_authority":False}
    qualified = [s for s in board if s["round_trips"] >= protocol.min_train_trades
                 and s["net_usd"] is not None and s["net_usd"] > 0]
    winner = max(qualified, key=lambda s:(s["net_usd"], -s["observed_drawdown_usd"], s["name"])) if qualified else None
    report = {"schema": 1, "authority": "RESEARCH_ONLY", "protocol": digest(asdict(protocol)),
              "candidate_registry": digest([asdict(c) for c in candidates]), "trials": len(candidates),
              "train_cases": len(train), "training_board": board, "selected": winner["name"] if winner else None,
              "holdout": None, "selected_config": None, "execution_authority": False, "broker_fills_verified": False,
"multiple_testing_adjustment_verified": False, "training_familywise_diagnostic": diagnostics,
              "diagnostic_policy": "fixed triple-fee, grid-delay cap, two-grid exit where feasible; never reselect"}
    outcomes = ()
    if winner:
        selected = next(c for c in candidates if c.name == winner["name"])
        report["selected_config"] = asdict(selected)
        holdout = opportunities(rows, stream, protocol, protocol.split_ns, protocol.end_ns, max_history)
        normal, outcomes = score(selected, holdout, protocol, 1)
        stressed, _ = score(selected, holdout, protocol, 3)
        baseline, _ = score(Candidate("control-always-long", 1, 0., "always_long"), holdout, protocol, 1)
        abstain, _ = score(Candidate("control-abstain", 1, 0., "abstain"), holdout, protocol, 1)
        comparable = normal["net_usd"] is not None and baseline["net_usd"] is not None
        # Fixed diagnostic alternatives, never fed back into winner selection.
        from dataclasses import replace
        slow_protocol = replace(protocol, latency_ns=protocol.grid_ns)
        slow_cases = opportunities(rows, stream, slow_protocol, protocol.split_ns, protocol.end_ns, max_history)
        slow, _ = score(selected, slow_cases, slow_protocol, 1)
        delayed = None
        if protocol.latency_ns < protocol.grid_ns:
            later_cases = opportunities(rows, stream, protocol, protocol.split_ns, protocol.end_ns,
                                        max_history, exit_grids=2)
            delayed, _ = score(selected, later_cases, protocol, 1)
        report["holdout"] = {"normal": normal, "fixed_latency_counterfactual": slow,
                             "fixed_later_exit_counterfactual": delayed, "triple_fee_stress": stressed, "matched_long": baseline,
                             "matched_abstain": abstain, "delta_vs_long_usd": normal["net_usd"]-baseline["net_usd"] if comparable else None,
                             "qualification": "NOT_QUALIFIED_RESEARCH_ONLY"}
    report["receipt"] = digest(report)
    return report, outcomes


def decay_observatory(outcomes, *, block=10):
    """Chronological disjoint block evidence, not fitted alpha lifetime."""
    integer(block, 2, 10000)
    outcomes = tuple(outcomes)
    if any(a["decision_ns"] >= b["decision_ns"] for a,b in zip(outcomes,outcomes[1:])):
        raise ValueError("outcome chronology")
    completed = []
    for i in range(0, len(outcomes)-block+1, block):
        items = outcomes[i:i+block]
        values = [r["pnl"] for r in items]
        completed.append({"start_ns": items[0]["decision_ns"], "end_ns": items[-1]["decision_ns"],
                          "observations": block, "mean_usd": statistics.mean(values) if None not in values else None,
                          "unresolved": values.count(None)})
    report = {"blocks": completed, "discarded_partial_block": len(outcomes)%block,
              "half_life_estimate": None, "reason": "block diagnostics only; prospective independent evidence required",
              "execution_authority": False}
    report["receipt"] = digest(report)
    return report
