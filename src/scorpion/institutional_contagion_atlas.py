"""Prespecified cross-asset propagation diagnostics with reverse-lag controls.

No causal DAG or tradeable edge certification. A reverse association can
coexist with a forward one; neither identifies a causal market participant.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .institutional_cross_asset import Observation, lag_diagnostic
from .institutional_filings import MAX_NS
from .institutional_flow import NS_SECOND, symbol
from .market_intelligence_assets import integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Edge:
    lead: str
    lagged: str
    lag_steps: int

    def __post_init__(self) -> None:
        symbol(self.lead)
        symbol(self.lagged)
        if self.lead == self.lagged:
            raise ValueError("self edge")
        integer(self.lag_steps, 1, 100)


def analyze(edges: tuple[Edge, ...], series: dict[str, tuple[Observation, ...]], *,
            declared_freeze_ns: int, split_ns: int, as_of_ns: int,
            interval_ns: int, embargo_ns: int) -> dict[str, Any]:
    integer(declared_freeze_ns, 1, MAX_NS)
    integer(split_ns, declared_freeze_ns+1, MAX_NS)
    integer(as_of_ns, split_ns, MAX_NS)
    integer(interval_ns, 1, 86400*NS_SECOND)
    integer(embargo_ns, 1, 7*86400*NS_SECOND)
    if not 1 <= len(edges) <= 64 or len(set(edges)) != len(edges):
        raise ValueError("edge roster")
    instruments = {x for e in edges for x in (e.lead, e.lagged)}
    if set(series) != instruments or sum(len(s) for s in series.values()) > 100_000:
        raise ValueError("contagion series roster")
    for name, values in series.items():
        symbol(name)
        if not values or any(x.event_ns <= declared_freeze_ns for x in values):
            raise ValueError("series precedes declared freeze")
        # All instruments share a common epoch-aligned sampling grid. Missing
        # timestamps remain missing, not imputed or shifted.
        if any(x.event_ns % interval_ns for x in values):
            raise ValueError("nonaligned sampling grid")
    rows = []
    for edge in sorted(edges, key=lambda e: (e.lead, e.lagged, e.lag_steps)):
        args = {"as_of_ns": as_of_ns, "split_ns": split_ns, "interval_ns": interval_ns,
                "lag_steps": edge.lag_steps, "embargo_ns": embargo_ns}
        forward = lag_diagnostic(series[edge.lead], series[edge.lagged], **args)
        reverse = lag_diagnostic(series[edge.lagged], series[edge.lead], **args)
        a, b, r = forward["fit_correlation"], forward["holdout_correlation"], reverse[
            "holdout_correlation"]
        consistency = "INCOMPLETE"
        if a is not None and b is not None and r is not None:
            if a*b <= 0:
                consistency = "SIGN_NOT_PERSISTENT"
            elif abs(r) >= abs(b):
                consistency = "REVERSE_ASSOCIATION_NOT_WEAKER"
            else:
                consistency = "FORWARD_ASSOCIATION_STRONGER_DESCRIPTIVE_ONLY"
        rows.append({"lead": edge.lead, "lagged": edge.lagged, "lag_steps": edge.lag_steps,
                     "forward": forward, "reverse_control": reverse, "diagnostic": consistency,
                     "causal_link_verified": False, "edge_certified": False})
    report = {"schema": "scorpion.institutional-contagion-atlas.v1", "authority": "RESEARCH_ONLY",
              "as_of_ns": as_of_ns, "declared_freeze_ns": declared_freeze_ns,
              "prespecified_edge_roster_sha256": stable_hash(edges),
              "visible_series_sha256": stable_hash({
                  key: sorted((o for o in values if o.known_ns <= as_of_ns),
                              key=lambda o: (o.event_ns, o.known_ns))
                  for key, values in series.items()
              }), "edges": rows, "causality_verified": False, "independence_verified": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}
