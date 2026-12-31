"""Evidence lineage and independently signed, monotonic research quarantine."""
from __future__ import annotations

from collections import defaultdict, deque
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

POLICY = "scorpion.contamination-policy.v1"
INCIDENT = "scorpion.contamination-incident.v1"
REASONS = ("SOURCE_INTEGRITY", "LOOKAHEAD", "LICENSING", "METER_INTEGRITY", "REPLAY_MISMATCH")


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.contamination-incident.v1\0" + canonical_json(receipt).encode()


def register(policy: dict[str, Any]) -> int:
    _fields(policy, {"schema", "authority", "reviewer_key", "frozen_ns"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("quarantine scope")
    _hex(policy["reviewer_key"], 32)
    return integer(policy["frozen_ns"], 1, MAX_NS)


def dependencies(registry: Registry) -> dict[str, set[str]]:
    """Edges are exact evidence commitments, not model-name similarity."""
    children: dict[str, set[str]] = defaultdict(set)

    def link(parent: str, child: str) -> None:
        children[digest(parent)].add(digest(child))

    for plans, results in (
        (registry.execution_plans, registry.execution_results),
        (registry.regret_plans, registry.regret_results),
        (registry.capital_policies, registry.capital_results),
        (registry.transfer_plans, registry.transfer_results),
        (registry.learning_plans, registry.learning_results),
        (registry.audit_plans, registry.audit_results),
        (registry.ensemble_plans, registry.ensemble_results),
    ):
        for pin in plans:
            children.setdefault(pin, set())
            if pin in results:
                link(pin, results[pin]["report_sha256"])
    for pin, result in registry.execution_results.items():
        link(result["observation_sha256"], result["report_sha256"])
        for row in registry.execution_entries[pin]["observation"]["payload"]["orders"]:
            link(row["source_sha256"], result["report_sha256"])
    for pin, plan in registry.regret_plans.items():
        parent = plan["memory_plan_sha256"]
        link(parent, pin)
        if parent in registry.execution_results:
            link(registry.execution_results[parent]["report_sha256"], pin)
        if pin in registry.regret_results:
            report = registry.regret_results[pin]
            for row in report["evidence"]:
                for key in ("capture_head", "capture_report_sha256"):
                    link(row[key], report["report_sha256"])
    for pin, policy in registry.capital_policies.items():
        for parent in policy["regret_plan_pins"]:
            link(parent, pin)
            if parent in registry.regret_results:
                link(registry.regret_results[parent]["report_sha256"], pin)
            witness = registry.capital_witnesses.get((pin, parent))
            if witness:
                link(stable_hash(witness), pin)
    for pin, plan in registry.transfer_plans.items():
        for key in ("source_policy_sha256", "target_policy_sha256"):
            parent = plan[key]
            link(parent, pin)
            if parent in registry.capital_results:
                link(registry.capital_results[parent]["report_sha256"], pin)
    for pin, policy in registry.passport_policies.items():
        parent = policy["transfer_plan_sha256"]
        link(parent, pin)
        if parent in registry.transfer_results:
            link(registry.transfer_results[parent]["report_sha256"], pin)
        if pin in registry.passport_entries:
            link(pin, stable_hash(registry.passport_entries[pin]))
    # Benchmark source identities are precommitted before evaluation.
    for plans in (registry.learning_plans, registry.audit_plans, registry.ensemble_plans):
        for pin, plan in plans.items():
            benchmark = plan.get("benchmark_plan", plan.get("benchmark"))
            if benchmark is None:
                raise ValueError("missing benchmark dependency")
            for case in benchmark["cases"]:
                if "source_sha256" in case:
                    link(case["source_sha256"], pin)
    for results in (registry.learning_results, registry.audit_results, registry.ensemble_results):
        for pin, result in results.items():
            evidence = result.get("evidence", {})
            if isinstance(evidence, dict):
                for kind, key in (("forecasts", "feature_sha256"), ("outcomes", "source_sha256")):
                    for row in evidence.get(kind, []):
                        if key in row:
                            link(row[key], pin)
    for pin, plan in registry.ensemble_plans.items():
        for member in plan["members"]:
            parent = member["parent_audit_plan_sha256"]
            link(parent, pin)
            if parent in registry.audit_results:
                link(registry.audit_results[parent]["report_sha256"], pin)
    for pin, result in registry.screenshot_results.items():
        for field in ("image_sha256", "source_sha256", "recognition_sha256", "quote_id_sha256",
                      "policy_sha256"):
            if result[field] is not None:
                link(result[field], pin)
        candidate = result["candidate"]
        if candidate is not None:
            link(pin, candidate["intent_id"])
    if registry.screenshot_replay_policy is not None:
        policy = registry.screenshot_replay_policy
        link(policy["screenshot_policy_sha256"], stable_hash(policy))
    for pin, result in registry.screenshot_replay_results.items():
        link(pin, result["report_sha256"])
        link(result["policy_sha256"], result["report_sha256"])
        for quote in result["quote_sha256"]:
            link(quote, result["report_sha256"])
    if registry.screenshot_shadow_policy is not None:
        policy = registry.screenshot_shadow_policy
        link(policy["screenshot_policy_sha256"], stable_hash(policy))
    for pin, booking in registry.screenshot_shadow_bookings.items():
        link(pin, booking["report_sha256"])
        link(booking["campaign_sha256"], booking["report_sha256"])
        link(booking["intent_id"], booking["report_sha256"])
    for pin, plan in registry.margin_predictions.items():
        link(pin, stable_hash(plan))
    for pin, report in registry.broker_evidence.items():
        for source in report["source_sha256"]:
            link(source, pin)
        link(pin, report["report_sha256"])
        link(report["solvency_report"]["report_sha256"], report["report_sha256"])
    for pin, settlement in registry.portfolio.settlements.items():
        link(stable_hash(settlement), pin)
    return dict(children)


def descendants(children: dict[str, set[str]], roots: set[str]) -> set[str]:
    seen = set(roots)
    queue = deque(sorted(roots))
    while queue:
        for child in children.get(queue.popleft(), set()):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    return seen


def verify(entry: dict[str, Any], registry: Registry) -> int:
    _fields(entry, {"schema", "authority", "receipt", "signature"})
    policy = registry.contamination_policy
    if policy is None or (entry["schema"], entry["authority"]) != (INCIDENT, "RESEARCH_ONLY"):
        raise ValueError("quarantine policy required")
    receipt = entry["receipt"]
    _fields(receipt, {"policy_sha256", "root_sha256", "case_sha256", "reason", "reviewed_ns"})
    if receipt["policy_sha256"] != stable_hash(policy) or receipt["reason"] not in REASONS:
        raise ValueError("quarantine receipt scope")
    root = digest(receipt["root_sha256"])
    case = digest(receipt["case_sha256"])
    if case in registry.contamination_incidents:
        raise ValueError("duplicate quarantine case")
    graph = dependencies(registry)
    if root not in graph and not any(root in values for values in graph.values()):
        raise ValueError("unknown quarantine evidence")
    clock = integer(receipt["reviewed_ns"], max(registry.last_clock, policy["frozen_ns"]), MAX_NS)
    try:
        Ed25519PublicKey.from_public_bytes(_hex(policy["reviewer_key"], 32)).verify(
            _hex(entry["signature"], 64), signing_bytes(receipt))
    except InvalidSignature as exc:
        raise ValueError("quarantine signature") from exc
    return clock


def blocked(registry: Registry) -> set[str]:
    roots = {e["receipt"]["root_sha256"] for e in registry.contamination_incidents.values()}
    return descendants(dependencies(registry), roots)


def report(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    children = dependencies(registry)
    isolated = blocked(registry)
    roots = sorted({e["receipt"]["root_sha256"] for e in registry.contamination_incidents.values()})
    impact = [{"root_sha256": root, "dependency_count": len(descendants(children, {root}))-1}
              for root in roots]
    result = {"schema": "scorpion.alpha-dependency-cartography.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head),
              "as_of_ns": integer(as_of_ns, registry.last_clock, MAX_NS),
              "policy_configured": registry.contamination_policy is not None,
              "edges": [{"evidence": a, "dependent": b} for a in sorted(children)
                        for b in sorted(children[a])],
              "quarantine_roots": roots, "quarantined_sha256": sorted(isolated),
              "incident_impact": impact, "causality_verified": False,
              "all_dependencies_known": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
