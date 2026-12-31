"""Durable declared research budget and contextual replication ledger.

This is an offline accounting and experiment-design control, not a cloud quota,
billing verifier, autonomous scheduler, investment allocation or deployment gate.
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_learning_rules as lr
from .execution_meta_labels import _fields, _hex
from .institutional_benchmark import _json_fraction, validate_plan
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

POLICY = "scorpion.research-portfolio-policy.v1"
RESERVE = "scorpion.research-portfolio-reservation.v1"
SETTLE = "scorpion.research-portfolio-settlement.v1"
MAX_COST = 10**15
MIN_REPLICATIONS = 3


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.research-portfolio-meter.v1\0" + canonical_json(receipt).encode()


def scope(plan: dict[str, Any]) -> tuple[Any, ...]:
    _, inner = lr.validate_learning_plan(plan)
    cases, _ = validate_plan(inner)
    return (inner["baseline"], plan["candidate"], inner["target_definition_sha256"],
            inner["data_class"], tuple(sorted({c.feature_recipe_sha256 for c in cases})),
            lr.rules_digest(plan))


class Portfolio:
    """Reconstructed from the shared CAS archive; only journal append commits state."""

    def __init__(self) -> None:
        self.policy: dict[str, Any] | None = None
        self.reservations: dict[str, dict[str, Any]] = {}
        self.settlements: dict[str, dict[str, Any]] = {}
        self.meter_ids: set[str] = set()
        self.edges: dict[str, tuple[str, str]] = {}

    def register(self, policy: dict[str, Any]) -> int:
        _fields(policy, {"schema", "authority", "frozen_ns", "expires_ns",
                         "budget_microusd", "meter_key", "data_class"})
        if self.policy is not None:
            raise ValueError("portfolio policy already frozen")
        if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
            raise ValueError("portfolio policy scope")
        clock = integer(policy["frozen_ns"], 1, MAX_NS)
        integer(policy["expires_ns"], clock+1, MAX_NS)
        integer(policy["budget_microusd"], 1, MAX_COST)
        _hex(policy["meter_key"], 32)
        if policy["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL",
                                       "DECLARED_PROSPECTIVE"):
            raise ValueError("portfolio evidence class")
        self.policy = policy
        return clock

    def totals(self) -> tuple[int, int]:
        spent = sum(s["receipt"]["cost_microusd"] for s in self.settlements.values())
        held = sum(r["maximum_cost_microusd"] for pin, r in self.reservations.items()
                   if pin not in self.settlements)
        return spent, held

    def reserve(self, row: dict[str, Any], plans: dict[str, dict[str, Any]],
                results: dict[str, dict[str, Any]]) -> int:
        _fields(row, {"schema", "authority", "policy_sha256", "maximum_cost_microusd",
                      "learning_plan", "source_claim_sha256"})
        policy = self.policy
        if (policy is None or row["policy_sha256"] != stable_hash(policy)
                or (row["schema"], row["authority"]) != (RESERVE, "RESEARCH_ONLY")):
            raise ValueError("portfolio reservation scope")
        plan = row["learning_plan"]
        target_claim, inner = lr.validate_learning_plan(plan)
        pin = stable_hash(plan)
        clock = integer(inner["declared_freeze_ns"], policy["frozen_ns"], policy["expires_ns"]-1)
        target_cases, _ = validate_plan(inner)
        if (inner["data_class"] != policy["data_class"] or pin in plans
                or max(c.label_event_ns for c in target_cases) > policy["expires_ns"]):
            raise ValueError("portfolio plan outside policy")
        amount = integer(row["maximum_cost_microusd"], 1, policy["budget_microusd"])
        spent, held = self.totals()
        if spent+held+amount > policy["budget_microusd"]:
            raise ValueError("declared portfolio budget exhausted")
        source = row["source_claim_sha256"]
        if source is not None:
            digest(source)
            if source == target_claim:
                raise ValueError("replication needs distinct context")
            # Include every registered source cohort, not a chosen favorable result.
            source_plans = [(p, entry) for p, entry in plans.items()
                            if lr.validate_learning_plan(entry)[0] == source]
            if not source_plans:
                raise ValueError("replication source missing")
            source_groups: set[str] = set()
            for source_pin, entry in source_plans:
                result = results.get(source_pin)
                if (scope(entry) != scope(plan) or result is None
                        or result["disposition"] != "THRESHOLD_MET_REVIEW_ONLY"
                        or result["as_of_ns"] >= clock):
                    raise ValueError("replication source not uniformly resolved and matched")
                original, _ = validate_plan(entry["benchmark_plan"])
                if (max(c.label_event_ns for c in original)
                        + entry["benchmark_plan"]["embargo_ns"] >= clock):
                    raise ValueError("replication source embargo")
                source_groups.update(c.leakage_group for c in original)
            # Disjoint leakage groups across all earlier replication attempts for the same edge.
            for old_pin, edge in self.edges.items():
                if edge == (source, target_claim):
                    old_cases, _ = validate_plan(plans[old_pin]["benchmark_plan"])
                    source_groups.update(c.leakage_group for c in old_cases)
            if source_groups & {c.leakage_group for c in target_cases}:
                raise ValueError("replication leakage group reuse")
            self.edges[pin] = (source, target_claim)
        self.reservations[pin] = row
        return clock

    def settle(self, row: dict[str, Any], results: dict[str, dict[str, Any]]) -> int:
        _fields(row, {"schema", "authority", "receipt", "signature"})
        receipt = row["receipt"]
        _fields(receipt, {"policy_sha256", "learning_plan_sha256", "learning_result_sha256",
                          "meter_id_sha256", "cost_microusd", "cpu_ns", "started_ns",
                          "finished_ns", "metered_ns"})
        pin = digest(receipt["learning_plan_sha256"])
        policy = self.policy
        if (policy is None or (row["schema"], row["authority"]) != (SETTLE, "RESEARCH_ONLY")
                or receipt["policy_sha256"] != stable_hash(policy)
                or pin not in self.reservations or pin in self.settlements):
            raise ValueError("portfolio settlement scope")
        result = results.get(pin)
        if result is None or receipt["learning_result_sha256"] != result["report_sha256"]:
            raise ValueError("settlement requires exact resolved evidence")
        meter_id = digest(receipt["meter_id_sha256"])
        if meter_id in self.meter_ids:
            raise ValueError("meter receipt reuse")
        freeze = self.reservations[pin]["learning_plan"]["benchmark_plan"]["declared_freeze_ns"]
        start = integer(receipt["started_ns"], freeze, result["as_of_ns"])
        end = integer(receipt["finished_ns"], result["as_of_ns"], MAX_NS)
        clock = integer(receipt["metered_ns"], end, MAX_NS)
        integer(receipt["cost_microusd"], 0, MAX_COST)
        integer(receipt["cpu_ns"], 0, 10**19)
        if start > end:
            raise ValueError("meter interval")
        try:
            Ed25519PublicKey.from_public_bytes(_hex(policy["meter_key"], 32)).verify(
                _hex(row["signature"], 64), signing_bytes(receipt))
        except InvalidSignature as exc:
            raise ValueError("portfolio meter signature") from exc
        # Record overspend as a real declared liability, never silently reject it.
        self.settlements[pin] = row
        self.meter_ids.add(meter_id)
        return clock

    def report(self, plans: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]],
               *, as_of_ns: int, head: str) -> dict[str, Any]:
        if self.policy is None:
            raise ValueError("portfolio not configured")
        spent, held = self.totals()
        budget = self.policy["budget_microusd"]
        by_claim: dict[str, list[str]] = {}
        for pin in self.reservations:
            claim, _ = lr.validate_learning_plan(plans[pin])
            by_claim.setdefault(claim, []).append(pin)
        rows = []
        for claim, pins in sorted(by_claim.items()):
            counts = Counter(results[p]["disposition"] if p in results else "UNRESOLVED"
                             for p in pins)
            cost = sum(self.settlements[p]["receipt"]["cost_microusd"]
                       for p in pins if p in self.settlements)
            deltas = []
            for p in pins:
                result = results.get(p)
                if result is None:
                    continue
                delta = result["benchmark"]["comparisons"][0]["paired_equal_group_brier_improvement"]
                if delta is not None and result["disposition"] != "COVERAGE_SHORTFALL":
                    deltas.append(Fraction(delta["numerator"], delta["denominator"]))
            all_claim_pins = {p for p, plan in plans.items()
                              if lr.validate_learning_plan(plan)[0] == claim}
            complete = (len(pins) >= MIN_REPLICATIONS and set(pins) == all_claim_pins
                        and len(deltas) == len(pins)
                        and all(p in self.settlements for p in pins))
            mean = sum(deltas, Fraction())/len(pins) if complete else None
            rows.append({"claim_sha256": claim, "cohorts": len(pins),
                         "unbudgeted_cohorts": len(all_claim_pins-set(pins)),
                         "dispositions": dict(sorted(counts.items())), "settled_cost_microusd": cost,
                         "equal_cohort_gain": _json_fraction(mean),
                         "mean_gain_per_declared_usd": _json_fraction(
                             mean*10**6/cost if mean is not None and cost else None)})
        edges = []
        for edge in sorted(set(self.edges.values())):
            pins = [p for p, pair in self.edges.items() if pair == edge]
            counts = Counter(results[p]["disposition"] if p in results else "UNRESOLVED"
                             for p in pins)
            source_current = [p for p, plan in plans.items()
                              if lr.validate_learning_plan(plan)[0] == edge[0]]
            source_valid = all(p in results and results[p]["disposition"] ==
                               "THRESHOLD_MET_REVIEW_ONLY" for p in source_current)
            source_groups = {c["leakage_group"] for p in source_current
                             for c in plans[p]["benchmark_plan"]["cases"]}
            target_groups = {c["leakage_group"] for p in pins
                             for c in plans[p]["benchmark_plan"]["cases"]}
            source_valid = source_valid and not (source_groups & target_groups)
            # All target attempts are retained, even unlinked cohorts after edge establishment.
            target_current = [p for p, plan in plans.items()
                              if lr.validate_learning_plan(plan)[0] == edge[1]]
            complete = (len(pins) >= MIN_REPLICATIONS and source_valid
                        and set(target_current) == set(pins)
                        and counts["THRESHOLD_MET_REVIEW_ONLY"] == len(pins)
                        and all(p in self.settlements for p in pins))
            edges.append({"source_claim_sha256": edge[0], "target_claim_sha256": edge[1],
                          "cohorts": len(pins), "dispositions": dict(sorted(counts.items())),
                          "status": "REPLICATION_THRESHOLD_MET_REVIEW_ONLY" if complete
                          else "ABSTAIN_OR_THRESHOLD_MISSED"})
        active = as_of_ns < self.policy["expires_ns"]
        output = {"schema": "scorpion.research-portfolio-report.v1", "authority": "RESEARCH_ONLY",
                  "journal_head": head, "as_of_ns": as_of_ns,
                  "policy_sha256": stable_hash(self.policy), "data_class": self.policy["data_class"],
                  "declared_budget_microusd": budget, "settled_cost_microusd": spent,
                  "held_cost_microusd": held, "unreserved_microusd": max(0, budget-spent-held),
                  "overcommitted_microusd": max(0, spent+held-budget),
                  "new_reservations_possible": active and spent+held < budget,
                  "unbudgeted_learning_cohorts": len(set(plans)-set(self.reservations)),
                  "claims": rows, "replication_edges": edges, "resource_usage_verified": False,
                  "statistical_significance_verified": False, "authorizes_orders": False,
                  "authorizes_spending": False, "authorizes_training": False,
                  "authorizes_model_promotion": False, "certifies_performance": False}
        return {**output, "report_sha256": stable_hash(output)}
