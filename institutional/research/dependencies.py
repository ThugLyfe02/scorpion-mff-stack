"""Causal-grid cross-asset dependency diagnostics, never causal attribution."""
from __future__ import annotations

import math
import statistics
from itertools import combinations
from institutional.evidence import digest
from .replay import Replay
from .contracts import integer, NS_MAX


def correlation(x, y):
    if len(x) != len(y) or len(x) < 3:
        return None
    try:
        return statistics.correlation(x, y)
    except statistics.StatisticsError:
        return None


def dependency_graph(rows, streams, cutoffs, *, max_age_ns, min_pairs=5):
    streams, cutoffs = tuple(streams), tuple(cutoffs)
    if not 2 <= len(streams) <= 32 or len(set(streams)) != len(streams):
        raise ValueError("stream scope")
    if not 3 <= len(cutoffs) <= 10_000 or any(a >= b for a,b in zip(cutoffs,cutoffs[1:])):
        raise ValueError("strictly increasing bounded grid required")
    integer(min_pairs, 3, len(cutoffs))
    if len(cutoffs)*len(streams) > 100_000:
        raise ValueError("panel budget")
    replay = Replay(rows)
    returns = {stream: {} for stream in streams}
    prior = {}
    for cutoff, panel in replay.panel(streams, cutoffs, max_age_ns):
        for stream, book in panel.items():
            if book.quote is None:
                prior.pop(stream, None)
                continue
            mid = book.quote.midpoint
            if stream in prior:
                returns[stream][cutoff] = math.log(mid/prior[stream])
            prior[stream] = mid
    edges = []
    for a,b in combinations(streams,2):
        common = sorted(returns[a].keys() & returns[b].keys())
        coefficient = correlation([returns[a][t] for t in common], [returns[b][t] for t in common]) if len(common) >= min_pairs else None
        edges.append({"a": list(a), "b": list(b), "paired_observations": len(common),
                      "pearson_log_return": coefficient, "causal_claim": False})
    report = {"schema": 1, "grid": digest(cutoffs), "edges": edges, "authority": "RESEARCH_ONLY",
              "execution_authority": False, "as_of_ns": cutoffs[-1]}
    report["receipt"] = digest(report)
    return report
