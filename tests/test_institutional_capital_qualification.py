from __future__ import annotations

import unittest
from copy import deepcopy
from fractions import Fraction
from typing import Any

import test_institutional_execution_regret as fx
import test_institutional_research_allocation as research
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_capital_qualification as capital
from scorpion import institutional_economic_graph as economics
from scorpion.institutional_asset_journal import append, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


class TestCapital(unittest.TestCase):
    def setUp(self) -> None:
        fixture = fx.TestExecutionRegret()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fx = fixture
        self.witness_key = Ed25519PrivateKey.generate()
        self.pin = stable_hash(fixture.plan)
        self.policy = {"schema": capital.POLICY, "authority": "RESEARCH_ONLY",
                       "model_revision_sha256": fixture.parent["model_revision_sha256"],
                       "account_pin": fixture.parent["account_pin"], "data_class": "SYNTHETIC",
                       "frozen_ns": fixture.plan["frozen_ns"], "cutoff_ns": fixture.clock+100,
                       "regret_plan_pins": [self.pin], "witness_key": fx.key(self.witness_key),
                       "fee_multiplier_ppm": 2_000_000, "filled_impact_ppm": 1000,
                       "unfilled_shock_ppm": 2000, "tail_mass_ppm": 200_000,
                       "max_tail_cost_ppm": 9300, "max_single_cost_ppm": 9300,
                       "max_cohort_mean_ppm": 9300, "minimum_fill_ppm": 800_000}
        self.db = fixture.db
        self.head = append(self.db, GENESIS, fixture.parent)
        self.head = append(self.db, self.head, fixture.plan)

    def register(self) -> None:
        _, self.head = run(self.db, self.head, self.policy, as_of_ns=self.policy["frozen_ns"])

    def parent(self) -> None:
        self.head = append(self.db, self.head, self.fx.entry)
        self.regret_report = self.fx.derive()
        self.head = append(self.db, self.head, self.fx.signed_entry(self.regret_report))

    def witness_manifest(self) -> dict[str, Any]:
        source = self.fx.source
        return {"schema": capital.REPLAY_PREVIEW, "authority": "RESEARCH_ONLY",
                "policy_sha256": stable_hash(self.policy), "regret_plan_sha256": self.pin,
                "reviewed_ns": self.fx.replay_clock+2,
                "captures": [{"journal": str(source.journal), "policy": source.policy,
                              "policy_pin": source.policy_pin,
                              "external_head": source.external_head}]}

    def witness(self) -> dict[str, Any]:
        manifest = self.witness_manifest()
        receipt, same = run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])
        self.assertEqual(same, self.head)
        signature = self.witness_key.sign(capital.signing_bytes(receipt)).hex()
        manifest.update(schema=capital.REPLAY_FINALIZE, signature=signature)
        _, self.head = run(self.db, self.head, manifest, as_of_ns=receipt["reviewed_ns"])
        return receipt

    def finalize(self) -> dict[str, Any]:
        result, self.head = run(self.db, self.head, {
            "schema": capital.FINALIZE, "authority": "RESEARCH_ONLY",
            "policy_sha256": stable_hash(self.policy)}, as_of_ns=self.policy["cutoff_ns"])
        return result

    def graph(self, clock: int | None = None) -> dict[str, Any]:
        result, same = run(self.db, self.head, {
            "schema": economics.INPUT, "authority": "RESEARCH_ONLY",
            "model_revision_sha256": self.policy["model_revision_sha256"],
            "account_pin": self.policy["account_pin"], "data_class": "SYNTHETIC"},
                           as_of_ns=clock or self.policy["cutoff_ns"])
        self.assertEqual(same, self.head)
        return result

    def test_exact_cost_stress_and_durable_graph(self) -> None:
        self.register()
        self.parent()
        self.witness()
        result = self.finalize()
        self.assertEqual(result["status"], "CAPITAL_COST_THRESHOLDS_MET_REVIEW_ONLY")
        self.assertEqual(Fraction(**result["upper_tail_downside_cost_ppm"]), 9200)
        self.assertEqual(Fraction(**result["worst_single_downside_cost_ppm"]), 9200)
        self.assertEqual(result["comparable_cases"], 5)
        self.assertFalse(result["portfolio_drawdown_modeled"])
        self.assertFalse(result["authorizes_orders"])
        graph = self.graph()
        self.assertEqual(graph, self.graph())
        types = {r["kind"] for r in graph["nodes"]}
        self.assertTrue({"CAPTURE_SNAPSHOT", "REPLAY_WITNESS", "CAPITAL_REPORT", "SIGNED_OBSERVATION"}
                        <= types)
        identities = {r["id"] for r in graph["nodes"]}
        self.assertTrue(all(r["from"] in identities and r["to"] in identities
                            for r in graph["edges"]))
        self.assertEqual(verify(self.db, self.head)["capital_results"], 1)
        self.assertFalse(graph["counts_independent_samples"])

    def test_tail_exact_fractional_boundary(self) -> None:
        self.assertEqual(capital._upper_tail([Fraction(1), Fraction(3), Fraction(9)], 500_000), 7)

    def test_cost_and_fill_thresholds(self) -> None:
        self.policy["max_tail_cost_ppm"] = 9000
        self.policy["max_single_cost_ppm"] = 9000
        self.policy["max_cohort_mean_ppm"] = 9000
        self.policy["minimum_fill_ppm"] = 900_000
        self.register()
        self.parent()
        self.witness()
        result = self.finalize()
        self.assertEqual(result["flags"], ["COHORT_MEAN_BREACH", "FILL_FLOOR_BREACH",
                                          "SINGLE_COST_BREACH", "TAIL_COST_BREACH"])

    def test_missing_witness_never_qualifies(self) -> None:
        self.register()
        self.parent()
        result = self.finalize()
        self.assertIn("REPLAY_WITNESS_MISSING_AT_CUTOFF", result["flags"])
        self.assertIsNone(result["upper_tail_downside_cost_ppm"])
        with self.assertRaisesRegex(ValueError, "clock regression|finalized"):
            self.witness()

    def test_missing_regret_never_qualifies(self) -> None:
        self.register()
        result = self.finalize()
        self.assertIn("REGRET_MISSING_AT_CUTOFF", result["flags"])

    def test_reject_post_observation_registration(self) -> None:
        self.parent()
        with self.assertRaisesRegex(ValueError, "already observed"):
            append(self.db, self.head, self.policy)

    def test_reject_reused_parent(self) -> None:
        self.register()
        other = deepcopy(self.policy)
        other["max_tail_cost_ppm"] += 1
        with self.assertRaisesRegex(ValueError, "not eligible"):
            append(self.db, self.head, other)

    def test_key_separation(self) -> None:
        self.policy["witness_key"] = self.fx.plan["reviewer_key"]
        with self.assertRaisesRegex(ValueError, "key conflict"):
            self.register()

    def test_wrong_capture_cannot_replay(self) -> None:
        self.register()
        self.parent()
        manifest = self.witness_manifest()
        manifest["captures"][0]["external_head"] = GENESIS
        with self.assertRaises(ValueError):
            run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])

    def test_witness_forgery_and_duplicate(self) -> None:
        self.register()
        self.parent()
        manifest = self.witness_manifest()
        receipt, _ = run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])
        manifest.update(schema=capital.REPLAY_FINALIZE, signature="0"*128)
        with self.assertRaisesRegex(ValueError, "signature"):
            run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])
        receipt["capture_commitment_sha256"] = "f"*64
        crafted = {"schema": capital.REPLAY, "authority": "RESEARCH_ONLY", "receipt": receipt,
                   "signature": self.witness_key.sign(capital.signing_bytes(receipt)).hex()}
        with self.assertRaisesRegex(ValueError, "commitment differs"):
            append(self.db, self.head, crafted)
        self.witness()
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.witness()

    def test_cutoff_and_graph_unresolved_visible(self) -> None:
        self.register()
        with self.assertRaises(ValueError):
            run(self.db, self.head, {"schema": capital.FINALIZE, "authority": "RESEARCH_ONLY",
                                    "policy_sha256": stable_hash(self.policy)},
                as_of_ns=self.policy["cutoff_ns"]-1)
        graph = self.graph()
        self.assertIn("UNRESOLVED", [r["status"] for r in graph["nodes"]])
        self.assertEqual(graph["execution_campaigns"], 1)
        self.assertFalse(graph["model_deployment_verified"])

    def test_result_tamper_rejected(self) -> None:
        self.register()
        self.parent()
        self.witness()
        from scorpion.institutional_asset_journal import _scan
        from scorpion.market_asset_memory import _connect

        db = _connect(self.db)
        try:
            _, _, registry = _scan(db, self.head)
        finally:
            db.close()
        report = capital.assess(self.policy, registry, as_of_ns=self.policy["cutoff_ns"])
        report["flags"].append("FORGED")
        with self.assertRaisesRegex(ValueError, "replay differs"):
            append(self.db, self.head, report)

    def test_scope_roster_cannot_omit_other_registered_parent(self) -> None:
        other = deepcopy(self.fx.parent)
        payload = other["plan"]["payload"]
        payload["campaign"] = "c"*32
        supervisor = Ed25519PrivateKey.generate()
        for i, case in enumerate(payload["cases"]):
            case["scenario"]["identity"] = f"{500+i:032x}"
            case["scenario"]["decision_ns"] += 20_000
            case["client_order_sha256"] = stable_hash(("other", i))
        other["plan"] = fx.signed(supervisor, "supervisor", payload)
        other["plan_pin"] = stable_hash(payload)
        other["supervisor_key"] = fx.key(supervisor)
        self.head = append(self.db, self.head, other)
        with self.assertRaisesRegex(ValueError, "omits registered parent"):
            self.register()

    def test_declared_prediction_hash_link_not_causality(self) -> None:
        self.register()
        self.parent()
        self.witness()
        self.finalize()
        frozen = self.policy["cutoff_ns"]+100
        plan, _, _ = research.fixture(10, self.policy["model_revision_sha256"], frozen=frozen)
        self.head = append(self.db, self.head, plan)
        graph = self.graph(frozen)
        self.assertEqual(graph["related_prediction_plans"], 1)
        self.assertIn("SHARES_DECLARED_MODEL_DIGEST_ONLY", {r["relation"] for r in graph["edges"]})
        self.assertFalse(graph["prediction_execution_causality_verified"])
