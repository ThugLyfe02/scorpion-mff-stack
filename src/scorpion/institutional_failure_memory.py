"""Preserve unsuccessful research and screenshot refusals; never train or trade."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

from . import institutional_integrity as integrity
from . import institutional_learning_rules as learning
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

INPUT = "scorpion.research-failure-memory-input.v1"


def report(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    """Record all research dispositions including unresolved or contaminated attempts."""
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    blocked = integrity.blocked(registry)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pin, plan in sorted(registry.learning_plans.items(),
                            key=lambda row: row[1]["benchmark_plan"]["declared_freeze_ns"]):
        claim, benchmark = learning.validate_learning_plan(plan)
        result = registry.learning_results.get(pin)
        disposition = "UNRESOLVED" if result is None else result["disposition"]
        settled = registry.portfolio.settlements.get(pin)
        cost = None if settled is None else settled["receipt"]["cost_microusd"]
        isolated = pin in blocked or (result is not None and result["report_sha256"] in blocked)
        fingerprint = stable_hash((claim, learning.rules_digest(plan), disposition))
        groups[claim].append({"plan_sha256": pin, "freeze_ns": benchmark["declared_freeze_ns"],
                              "report_sha256": None if result is None else result["report_sha256"],
                              "disposition": disposition, "failure_fingerprint_sha256": fingerprint,
                              "declared_cost_microusd": cost, "quarantined": isolated})
    claims = []
    for claim, attempts in sorted(groups.items()):
        failures = Counter(row["failure_fingerprint_sha256"] for row in attempts
                           if row["disposition"] not in ("THRESHOLD_MET_REVIEW_ONLY", "UNRESOLVED"))
        claims.append({"claim_sha256": claim, "attempts": attempts,
                       "repeated_failure_fingerprints": sorted(
                           k for k, v in failures.items() if v > 1),
                       "unsettled_or_unbudgeted_attempts": sum(
                           r["declared_cost_microusd"] is None for r in attempts),
                       "declared_failed_cost_microusd": sum(
                           r["declared_cost_microusd"] or 0 for r in attempts
                           if r["disposition"] not in ("THRESHOLD_MET_REVIEW_ONLY", "UNRESOLVED"))})
    screenshot_reasons: Counter[str] = Counter()
    for pin, row in registry.screenshot_results.items():
        screenshot_reasons.update(row["reasons"])
        if pin in blocked:
            screenshot_reasons["QUARANTINED"] += 1
    result = {"schema": "scorpion.research-failure-memory.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head), "as_of_ns": clock, "claims": claims,
              "screenshot_refusal_counts": dict(sorted(screenshot_reasons.items())),
              "screenshot_observations": len(registry.screenshot_results),
              "cost_receipts_authentic_to_configured_meter_only": True,
              "economic_causality_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
