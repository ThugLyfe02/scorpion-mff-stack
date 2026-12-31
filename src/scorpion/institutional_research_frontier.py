"""Observed-size support and declared research genealogy from one verified head.

No statistical independence, causal effect, true liquidity capacity, model
deployment, or execution authority is inferred from these diagnostics.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from . import institutional_execution_transfer as transfer
from .execution_meta_labels import _fields
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

CAPACITY_INPUT = "scorpion.observed-size-frontier-input.v1"
GENEALOGY_INPUT = "scorpion.research-genealogy-input.v1"
Bucket = tuple[str, str, str, int]


def _scope(policy: dict[str, Any], account: str, data_class: str) -> bool:
    return bool(policy["account_pin"] == account and policy["data_class"] == data_class)


def capacity(registry: Registry, manifest: dict[str, Any], *, head: str,
             as_of_ns: int) -> dict[str, Any]:
    """Require every size in an explicit grid, never interpolate or extrapolate."""
    _fields(manifest, {"schema", "authority", "anchor_policy_sha256", "sizes",
                       "spread_cutpoints_ppm", "min_cases_per_size", "min_cohorts_per_size",
                       "max_worst_cost_ppm", "min_fill_ppm"})
    if (manifest["schema"], manifest["authority"]) != (CAPACITY_INPUT, "RESEARCH_ONLY"):
        raise ValueError("frontier scope")
    digest(head)
    integer(as_of_ns, registry.last_clock, MAX_NS)
    anchor = registry.capital_policies.get(digest(manifest["anchor_policy_sha256"]))
    if anchor is None:
        raise ValueError("frontier anchor missing")
    sizes = manifest["sizes"]
    cuts = manifest["spread_cutpoints_ppm"]
    for value, limit, bound in ((sizes, 32, 10**9), (cuts, 5, 2*SCALE)):
        if (not isinstance(value, list) or not 1 <= len(value) <= limit
                or value != sorted(set(integer(x, 1, bound) for x in value))):
            raise ValueError("frontier ordered roster")
    min_cases = integer(manifest["min_cases_per_size"], 2, 10_000)
    min_cohorts = integer(manifest["min_cohorts_per_size"], 2, 100)
    max_cost = integer(manifest["max_worst_cost_ppm"], 0, 10**9)
    min_fill = integer(manifest["min_fill_ppm"], 0, SCALE)
    flags: set[str] = set()
    all_cells: dict[tuple[Bucket, int], list[tuple[str, Fraction, Fraction]]] = defaultdict(list)
    groups: set[Bucket] = set()
    policy_rows = []
    observed_head: set[str] = set()
    observed_policy: set[str] = set()
    for pin, policy in sorted(registry.capital_policies.items()):
        if (not _scope(policy, anchor["account_pin"], anchor["data_class"])
                or policy["model_revision_sha256"] != anchor["model_revision_sha256"]):
            continue
        local_flags: set[str] = set()
        if any(policy[k] != anchor[k] for k in ("fee_multiplier_ppm", "filled_impact_ppm",
                                                "unfilled_shock_ppm")):
            local_flags.add("STRESS_SCOPE_DRIFT")
        result = registry.capital_results.get(pin)
        if result is None:
            local_flags.add("UNRESOLVED_CAPITAL_COHORT")
        else:
            if result["status"] != transfer.CAPITAL_PASS:
                local_flags.add("UNQUALIFIED_CAPITAL_COHORT")
            cells, heads, policies, missing = transfer._cells(result, registry, cuts)
            if missing:
                local_flags.add("MISSING_CASES")
            if heads & observed_head or policies & observed_policy:
                local_flags.add("SHARED_CAPTURE_LINEAGE")
            observed_head.update(heads)
            observed_policy.update(policies)
            for (instrument, side, mode, quantity, bucket), values in cells.items():
                key = (instrument, side, mode, bucket)
                groups.add(key)
                if quantity not in sizes:
                    local_flags.add("OBSERVED_SIZE_OUTSIDE_DECLARED_GRID")
                    continue
                all_cells[(key, quantity)].extend((pin, cost, fill) for cost, fill in values)
        flags.update(local_flags)
        policy_rows.append({"policy_sha256": pin, "flags": sorted(local_flags)})
    if not groups:
        flags.add("NO_OBSERVED_CELLS")
    rows = []
    for group in sorted(groups):
        prefix: int | None = None
        intact = not flags
        cells_out = []
        for size in sizes:
            samples = all_cells[(group, size)]
            cohort_count = len({pin for pin, _, _ in samples})
            worst = max((c for _, c, _ in samples), default=None)
            lowest_fill = min((f for _, _, f in samples), default=None)
            problems = []
            if len(samples) < min_cases or cohort_count < min_cohorts:
                problems.append("SPARSE_SIZE_SUPPORT")
            if worst is not None and worst > max_cost:
                problems.append("WORST_COST_LIMIT")
            if lowest_fill is not None and lowest_fill < min_fill:
                problems.append("FILL_FLOOR")
            intact = intact and not problems
            if intact:
                prefix = size
            cells_out.append({"size": size, "cases": len(samples), "declared_cohorts": cohort_count,
                              "worst_cost_ppm": _json_fraction(worst),
                              "minimum_fill_ppm": _json_fraction(lowest_fill),
                              "flags": problems, "within_supported_prefix": intact})
        rows.append({"instrument": group[0], "side": group[1], "mode": group[2],
                     "spread_bucket": group[3], "highest_contiguous_observed_size": prefix,
                     "size_cells": cells_out})
    output = {"schema": "scorpion.observed-size-frontier-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": as_of_ns, "input_sha256": stable_hash(manifest),
              "model_revision_sha256": anchor["model_revision_sha256"],
              "data_class": anchor["data_class"], "cohorts": policy_rows,
              "liquidity_cells": rows, "flags": sorted(flags),
              "actual_capacity_verified": False, "independent_samples_verified": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**output, "report_sha256": stable_hash(output)}


def genealogy(registry: Registry, manifest: dict[str, Any], *, head: str,
              as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "account_pin", "data_class"})
    if (manifest["schema"], manifest["authority"]) != (GENEALOGY_INPUT, "RESEARCH_ONLY"):
        raise ValueError("genealogy scope")
    account = digest(manifest["account_pin"])
    data_class = manifest["data_class"]
    if data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("genealogy class")
    digest(head)
    integer(as_of_ns, registry.last_clock, MAX_NS)
    nodes: set[str] = set()
    arcs: dict[str, set[str]] = defaultdict(set)
    children: dict[str, set[str]] = defaultdict(set)
    shared_captures: dict[str, set[str]] = defaultdict(set)
    edges = []
    failure_counts: Counter[str] = Counter()
    # A fingerprint is a descriptive category, not independent new information.
    novel: set[str] = set()
    total_units = 0
    accepted = 0
    for policy in registry.capital_policies.values():
        if not _scope(policy, account, data_class):
            continue
        model = policy["model_revision_sha256"]
        nodes.add(model)
        for rpin in policy["regret_plan_pins"]:
            report = registry.regret_results.get(rpin)
            if report:
                for row in report["evidence"]:
                    shared_captures[row["capture_head"]].add(model)
    for pin, plan in sorted(registry.transfer_plans.items(),
                            key=lambda item: (item[1]["frozen_ns"], item[0])):
        s, t = transfer._policies(plan, registry)
        if not _scope(s, account, data_class):
            continue
        source, target = s["model_revision_sha256"], t["model_revision_sha256"]
        nodes.update((source, target))
        arcs[source].add(target)
        children[target].add(source)
        result = registry.transfer_results.get(pin)
        disposition = (result["status"] if result else
                       ("OVERDUE" if as_of_ns >= plan["deadline_ns"] else "OPEN"))
        flags = [] if result is None else result["flags"]
        total_units += plan["declared_research_units"]
        failure_counts.update(flags)
        fingerprint = stable_hash((source, target, flags)) if flags else None
        novel_here = fingerprint is not None and fingerprint not in novel
        if fingerprint:
            novel.add(fingerprint)
        reviews = [(p, registry.passport_entries.get(p)) for p, review_policy
                   in registry.passport_policies.items()
                   if review_policy["transfer_plan_sha256"] == pin]
        review_status = "NO_SIGNED_REVIEW"
        if reviews and reviews[0][1] is not None:
            entry = reviews[0][1]
            assert entry is not None
            receipt = entry["receipt"]
            review_status = ("EXPIRED" if as_of_ns >= receipt["expires_ns"] else receipt["decision"])
            accepted += int(review_status == "ACCEPT_DIAGNOSTIC_ONLY")
        edges.append({"plan_sha256": pin, "source_revision": source, "target_revision": target,
                      "disposition": disposition, "passport_status": review_status,
                      "failure_fingerprint_sha256": fingerprint, "new_declared_failure_pattern":
                      novel_here, "flags": flags, "declared_research_units":
                      plan["declared_research_units"]})
    # Model revisions need not form a DAG; detect cycles instead of pretending.
    indegree = {n: len(children[n]) for n in nodes}
    queue = deque(sorted(n for n in nodes if indegree[n] == 0))
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for child in sorted(arcs[current]):
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    shared = [{"capture_head": h, "declared_revisions": sorted(ms)}
              for h, ms in sorted(shared_captures.items()) if len(ms) > 1]
    output = {"schema": "scorpion.research-genealogy-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": as_of_ns, "data_class": data_class,
              "account_pin": account, "revisions": sorted(nodes), "declared_transfer_edges": edges,
              "cycle_detected": visited != len(nodes), "shared_capture_heads": shared,
              "negative_findings": dict(sorted(failure_counts.items())),
              "unique_declared_failure_patterns": len(novel), "declared_research_units": total_units,
              "current_signed_acceptances": accepted,
              "distinct_failure_patterns_per_1000_declared_units": _json_fraction(
                  Fraction(len(novel)*1000, total_units) if total_units else None),
              "independent_source_verified": False, "causal_genealogy_verified": False,
              "actual_research_roi_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**output, "report_sha256": stable_hash(output)}
