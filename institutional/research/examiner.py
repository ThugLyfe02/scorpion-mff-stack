"""Research falsification checks; failures block qualification, never orders."""
from __future__ import annotations

from dataclasses import replace
from institutional.evidence import digest
from .replay import Replay
from .tournament import opportunities, score


def examine(rows, stream, candidate, protocol):
    """Metamorphic checks: prefix invariance, stricter fee stress, insufficient quote size."""
    split = protocol.split_ns
    pre = tuple(q for q in rows if q.available_ns < split)
    base = opportunities(rows, stream, protocol, protocol.start_ns, split, candidate.lookback)
    truncated = opportunities(pre, stream, protocol, protocol.start_ns, split, candidate.lookback)
    normal, _ = score(candidate, base, protocol, 1)
    costly, _ = score(candidate, base, protocol, 3)
    fee_monotonic = (normal["net_usd"] is None and costly["net_usd"] is None) or (
        normal["net_usd"] is not None and costly["net_usd"] is not None
        and costly["net_usd"] <= normal["net_usd"] + 1e-10)
    # A synthetic capacity perturbation is never admitted as observed evidence.
    small = tuple(replace(q, bid_size=1, ask_size=1) if q.kind in {"QUOTE","CORRECTION"} else q for q in rows)
    if protocol.quantity > 1:
        reduced = opportunities(small, stream, protocol, protocol.start_ns, split, candidate.lookback)
        reduced_score, _ = score(candidate, reduced, protocol, 1)
        capacity = reduced_score["round_trips"] == 0
    else:
        capacity = None
    checks = {"future_suffix_invariance": base == truncated, "triple_fee_monotonic": fee_monotonic,
              "insufficient_visible_capacity": capacity}
    report = {"checks": checks, "passed": all(v is not False for v in checks.values()),
              "scope": "metamorphic-research-only", "execution_authority": False}
    report["receipt"] = digest(report)
    return report
