"""Deterministic typed lineage from one verified journal snapshot.

Shared declared model digests are navigation links, not proof of code identity,
causal attribution, forecasting-to-execution binding or independent samples.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

INPUT = "scorpion.economic-graph-input.v1"


def graph(registry: Registry, *, revision: str, account: str, data_class: str,
          head: str, as_of_ns: int) -> dict[str, Any]:
    digest(revision)
    digest(account)
    digest(head)
    integer(as_of_ns, registry.last_clock, MAX_NS)
    if data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("economic graph data class")
    nodes: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str, str]] = set()

    def node(kind: str, pin: str, status: str) -> str:
        identity = stable_hash((kind, digest(pin)))
        record = {"id": identity, "kind": kind, "sha256": pin, "status": status}
        if identity in nodes and nodes[identity] != record:
            raise ValueError("economic graph node conflict")
        nodes[identity] = record
        return identity

    def edge(a: str, b: str, relation: str) -> None:
        edges.add((a, b, relation))

    model = node("DECLARED_MODEL_REVISION", revision, "IDENTITY_DECLARATION_ONLY")
    members = {}
    parents = {}
    for pin, entry in registry.execution_plans.items():
        plan = entry["plan"]["payload"]
        if (entry["model_revision_sha256"], entry["account_pin"], plan["data_class"]) != (
                revision, account, data_class):
            continue
        report = registry.execution_results.get(pin)
        p = node("EXECUTION_PLAN", pin, "OBSERVED" if report else "UNOBSERVED")
        parents[pin] = p
        edge(p, model, "DECLARES_REVISION")
        if report:
            r = node("EXECUTION_REPORT", report["report_sha256"],
                     "REVIEW_REQUIRED" if report["blockers"] else "RESEARCH_DIAGNOSTIC")
            edge(r, p, "FINALIZES")
            edge(r, node("SIGNED_OBSERVATION", report["observation_sha256"], "ATTESTED_DECLARATION"),
                 "USES")
    for pin, plan in registry.regret_plans.items():
        parent = plan["memory_plan_sha256"]
        if parent not in parents:
            continue
        report = registry.regret_results.get(pin)
        p = node("REGRET_PLAN", pin, "FINALIZED" if report else "UNRESOLVED")
        members[pin] = p
        edge(p, parents[parent], "DERIVES_FROM")
        if not report:
            continue
        r = node("REGRET_REPORT", report["report_sha256"], report["status"])
        edge(r, p, "FINALIZES")
        edge(r, node("EXECUTION_REPORT", report["memory_report_sha256"],
                     "REVIEW_REQUIRED" if registry.execution_results[parent]["blockers"]
                     else "RESEARCH_DIAGNOSTIC"), "REUSES_OBSERVATION")
        for row in report["evidence"]:
            capture = node("CAPTURE_SNAPSHOT", stable_hash((row["capture_head"],
                           row["capture_report_sha256"])), "REVIEWED_DECLARATION")
            edge(r, capture, "REPLAYED_FROM")
            edge(capture, node("CAPTURE_HEAD", row["capture_head"], "DECLARED_CHECKPOINT"),
                 "BINDS_HEAD")
            edge(capture, node("CAPTURE_REPORT", row["capture_report_sha256"],
                               "REVIEWED_DECLARATION"), "BINDS_REPORT")
    for pin, policy in registry.capital_policies.items():
        if (policy["model_revision_sha256"], policy["account_pin"], policy["data_class"]) != (
                revision, account, data_class):
            continue
        result = registry.capital_results.get(pin)
        p = node("CAPITAL_POLICY", pin, "FINALIZED" if result else "UNRESOLVED")
        for rpin in policy["regret_plan_pins"]:
            edge(p, members[rpin], "PRECOMMITS")
            witness = registry.capital_witnesses.get((pin, rpin))
            if witness:
                w = node("REPLAY_WITNESS", stable_hash(witness), "SIGNED_REPLAY_DECLARATION")
                edge(w, p, "ATTESTS_FOR")
                edge(w, node("REGRET_REPORT", witness["receipt"]["regret_report_sha256"],
                             registry.regret_results[rpin]["status"]), "MATCHES")
        if result:
            edge(node("CAPITAL_REPORT", result["report_sha256"], result["status"]), p, "FINALIZES")
    transfer_links = 0
    for pin, plan in registry.transfer_plans.items():
        endpoints = [plan["source_policy_sha256"], plan["target_policy_sha256"]]
        policies = [registry.capital_policies[p] for p in endpoints]
        if not any((policy["model_revision_sha256"], policy["account_pin"], policy["data_class"])
                   == (revision, account, data_class) for policy in policies):
            continue
        transfer_links += 1
        result = registry.transfer_results.get(pin)
        t = node("EXECUTION_TRANSFER_PLAN", pin, "FINALIZED" if result else "UNRESOLVED")
        for endpoint, policy, relation in zip(endpoints, policies,
                                               ("DECLARES_SOURCE", "PRECOMMITS_TARGET"), strict=True):
            capital_result = registry.capital_results.get(endpoint)
            capital_node = node("CAPITAL_POLICY", endpoint,
                                "FINALIZED" if capital_result else "UNRESOLVED")
            edge(t, capital_node, relation)
            edge(capital_node, node("DECLARED_MODEL_REVISION", policy["model_revision_sha256"],
                                   "IDENTITY_DECLARATION_ONLY"), "DECLARES_REVISION")
        if result:
            edge(node("EXECUTION_TRANSFER_REPORT", result["report_sha256"], result["status"]),
                 t, "FINALIZES")
        for passport_pin, policy in registry.passport_policies.items():
            if policy["transfer_plan_sha256"] != pin:
                continue
            passport_entry = registry.passport_entries.get(passport_pin)
            policy_node = node("TRANSFER_PASSPORT_POLICY", passport_pin,
                               "FINALIZED" if passport_entry else "UNRESOLVED")
            edge(policy_node, t, "PRECOMMITS_REVIEW")
            if passport_entry:
                edge(node("TRANSFER_PASSPORT", stable_hash(passport_entry),
                          passport_entry["receipt"]["decision"]), policy_node,
                     "ATTESTS_DIAGNOSTIC_ONLY")
    # Prediction-side joins are *only* same declared digest; different targets,
    # data classes and forecast populations must never be counted as execution samples.
    prediction_links = 0
    for kind, plans, results in (
            ("LEARNING", registry.learning_plans, registry.learning_results),
            ("MODEL_AUDIT", registry.audit_plans, registry.audit_results),
            ("ENSEMBLE", registry.ensemble_plans, registry.ensemble_results)):
        for pin, plan in plans.items():
            related = (plan.get("candidate") == revision if kind == "LEARNING" else
                       plan.get("full_model") == revision if kind == "MODEL_AUDIT" else
                       any(m["model"] == revision for m in plan["members"]))
            if not related:
                continue
            prediction_links += 1
            report = results.get(pin)
            p = node(kind+"_PLAN", pin, "FINALIZED" if report else "UNRESOLVED")
            edge(p, model, "SHARES_DECLARED_MODEL_DIGEST_ONLY")
            if report:
                status = report.get("status", report.get("disposition", "RESEARCH_DIAGNOSTIC"))
                edge(node(kind+"_REPORT", report["report_sha256"], status), p, "FINALIZES")
    result = {"schema": "scorpion.economic-evidence-graph.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": as_of_ns, "model_revision_sha256": revision,
              "account_pin": account, "data_class": data_class,
              "nodes": [nodes[k] for k in sorted(nodes)],
              "edges": [{"from": a, "to": b, "relation": r} for a, b, r in sorted(edges)],
              "execution_campaigns": len(parents), "regret_campaigns": len(members),
              "related_prediction_plans": prediction_links,
              "execution_transfer_plans": transfer_links,
              "counts_independent_samples": False,
              "model_deployment_verified": False, "prediction_execution_causality_verified": False,
              "source_authenticity_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
