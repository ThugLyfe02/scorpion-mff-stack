from __future__ import annotations

import unittest
from contextlib import closing
from copy import deepcopy
from fractions import Fraction
from typing import Any
from unittest.mock import patch

import test_institutional_capital_qualification as capital_fixture
import test_institutional_execution_regret as regret_fixture
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_capital_qualification as capital
from scorpion import institutional_economic_graph as graph
from scorpion import institutional_execution_transfer as transfer
from scorpion import institutional_portfolio_stress as stress
from scorpion import institutional_transfer_passport as passport
from scorpion.institutional_asset_journal import _scan, append, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS, _connect
from scorpion.provenance import stable_hash


class TestTransfer(unittest.TestCase):
    def setUp(self) -> None:
        first = capital_fixture.TestCapital()
        first.setUp()
        self.addCleanup(first.doCleanups)
        first.register()
        first.parent()
        first.witness()
        first.finalize()
        self.source = first
        second = regret_fixture.TestExecutionRegret()
        second.case_start = 100
        second.campaign = "c"*32
        second.revision = "d"*64
        with patch.object(regret_fixture.fx, "T", regret_fixture.fx.T+100_000):
            second.setUp()
        self.addCleanup(second.doCleanups)
        self.target = second
        self.key = Ed25519PrivateKey.generate()
        self.target_policy = {**first.policy, "model_revision_sha256": second.revision,
                              "frozen_ns": second.plan["frozen_ns"], "cutoff_ns": second.clock+100,
                              "regret_plan_pins": [stable_hash(second.plan)],
                              "witness_key": regret_fixture.key(self.key)}
        self.db = first.db
        self.head = append(self.db, first.head, second.parent)
        self.head = append(self.db, self.head, second.plan)
        self.head = append(self.db, self.head, self.target_policy)
        self.plan = {"schema": transfer.PLAN, "authority": "RESEARCH_ONLY",
                     "source_policy_sha256": stable_hash(first.policy),
                     "target_policy_sha256": stable_hash(self.target_policy),
                     "frozen_ns": second.plan["frozen_ns"],
                     "deadline_ns": self.target_policy["cutoff_ns"]+100,
                     "spread_cutpoints_ppm": [10_000, 30_000], "min_cases_per_cell": 5,
                     "max_mean_degradation_ppm": 0, "max_worst_degradation_ppm": 0,
                     "max_fill_degradation_ppm": 0, "declared_research_units": 100}

    def register(self) -> None:
        _, self.head = run(self.db, self.head, self.plan, as_of_ns=self.plan["frozen_ns"])

    def finish_target(self) -> None:
        t = self.target
        self.head = append(self.db, self.head, t.entry)
        self.head = append(self.db, self.head, t.signed_entry(t.derive()))
        source = t.source
        manifest = {"schema": capital.REPLAY_PREVIEW, "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(self.target_policy),
                    "regret_plan_sha256": stable_hash(t.plan),
                    "reviewed_ns": t.replay_clock+2,
                    "captures": [{"journal": str(source.journal), "policy": source.policy,
                                  "policy_pin": source.policy_pin,
                                  "external_head": source.external_head}]}
        receipt, _ = run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])
        manifest.update(schema=capital.REPLAY_FINALIZE,
                        signature=self.key.sign(capital.signing_bytes(receipt)).hex())
        _, self.head = run(self.db, self.head, manifest, as_of_ns=manifest["reviewed_ns"])
        _, self.head = run(self.db, self.head, {"schema": capital.FINALIZE,
                                               "authority": "RESEARCH_ONLY",
                                               "policy_sha256": stable_hash(self.target_policy)},
                           as_of_ns=self.target_policy["cutoff_ns"])

    def finalize(self) -> dict[str, Any]:
        report, self.head = run(self.db, self.head, {"schema": transfer.FINALIZE,
                                                    "authority": "RESEARCH_ONLY",
                                                    "plan_sha256": stable_hash(self.plan)},
                                as_of_ns=self.plan["deadline_ns"])
        return report

    def accounting(self, clock: int) -> dict[str, Any]:
        report, same = run(self.db, self.head, {"schema": transfer.YIELD_INPUT,
                                               "authority": "RESEARCH_ONLY"}, as_of_ns=clock)
        self.assertEqual(same, self.head)
        return report["rows"][0]

    def test_prospective_two_campaign_transfer_and_graph(self) -> None:
        self.register()
        self.finish_target()
        result = self.finalize()
        self.assertEqual(result["status"], transfer.PASS)
        self.assertEqual(result["cells"][0]["spread_bucket"], 1)
        self.assertEqual(result["cells"][0]["source_cases"], 5)
        self.assertEqual(Fraction(**result["cells"][0]["mean_cost_degradation_ppm"]), 0)
        self.assertFalse(result["causal_transfer_verified"])
        self.assertFalse(result["authorizes_orders"])
        self.assertEqual(verify(self.db, self.head)["transfer_results"], 1)
        self.assertEqual(self.accounting(self.plan["deadline_ns"])["attempts"], 1)
        for revision in (self.target.revision, self.source.policy["model_revision_sha256"]):
            result_graph, _ = run(self.db, self.head, {"schema": graph.INPUT,
                "authority": "RESEARCH_ONLY", "model_revision_sha256": revision,
                "account_pin": self.target_policy["account_pin"], "data_class": "SYNTHETIC"},
                as_of_ns=self.plan["deadline_ns"])
            self.assertEqual(result_graph["execution_transfer_plans"], 1)
            ids = {n["id"] for n in result_graph["nodes"]}
            self.assertTrue(all(e["from"] in ids and e["to"] in ids for e in result_graph["edges"]))

    def test_overdue_and_one_shot_failure(self) -> None:
        self.register()
        row = self.accounting(self.plan["deadline_ns"])
        self.assertEqual(row["dispositions"]["OVERDUE"], 1)
        self.assertEqual(Fraction(**row["all_attempt_pass_fraction"]), 0)
        result = self.finalize()
        self.assertEqual(result["flags"], ["TARGET_MISSING_AT_DEADLINE"])
        row = self.accounting(self.plan["deadline_ns"])
        self.assertEqual(row["negative_findings"], {"TARGET_MISSING_AT_DEADLINE": 1})
        self.assertEqual(Fraction(**row["resolved_per_1000_declared_units"]), 10)
        with self.assertRaisesRegex(ValueError, "finalized"):
            self.finalize()

    def test_target_reuse_and_future_clock(self) -> None:
        self.register()
        with self.assertRaisesRegex(ValueError, "reused"):
            append(self.db, self.head, {**self.plan, "declared_research_units": 200})
        with self.assertRaises(ValueError):
            run(self.db, self.head, {"schema": transfer.FINALIZE, "authority": "RESEARCH_ONLY",
                                    "plan_sha256": stable_hash(self.plan)},
                as_of_ns=self.plan["deadline_ns"]-1)

    def test_sparse_support_cannot_pass(self) -> None:
        self.plan["min_cases_per_cell"] = 6
        self.register()
        self.finish_target()
        result = self.finalize()
        self.assertIn("SPARSE_OR_UNMATCHED_CELL", result["flags"])
        self.assertIsNone(result["cells"][0]["mean_cost_degradation_ppm"])

    def test_no_post_observation_registration(self) -> None:
        self.head = append(self.db, self.head, self.target.entry)
        with self.assertRaisesRegex(ValueError, "observed"):
            append(self.db, self.head, self.plan)

    def test_red_team_target_deterioration_and_capture_alias(self) -> None:
        self.register()
        self.finish_target()
        with closing(_connect(self.db)) as db:
            _, _, registry = _scan(db, self.head)
        # Fault injection into an isolated decoded snapshot tests assessment defenses.
        # The journal itself would reject these unverified mutations.
        target = registry.capital_results[stable_hash(self.target_policy)]
        target["rows"][0]["cases"][0]["stressed_downside_cost_ppm"] = {
            "numerator": 20_000, "denominator": 1}
        target["rows"][0]["cases"][0]["fill_fraction"] = {"numerator": 1, "denominator": 2}
        report = registry.regret_results[stable_hash(self.target.plan)]
        source_report = registry.regret_results[self.source.pin]
        report["evidence"][0]["capture_head"] = source_report["evidence"][0]["capture_head"]
        result = transfer.assess(self.plan, registry, as_of_ns=self.plan["deadline_ns"])
        self.assertTrue({"MEAN_COST_DEGRADATION", "WORST_COST_DEGRADATION", "FILL_DEGRADATION",
                         "SHARED_CAPTURE_LINEAGE"} <= set(result["flags"]))
        self.assertEqual(result["status"], transfer.FAIL)
        report["evidence"][0]["decision_touch"] = [99, 107]
        result = transfer.assess(self.plan, registry, as_of_ns=self.plan["deadline_ns"])
        self.assertIn("CELL_SUPPORT_MISMATCH", result["flags"])

    def test_late_target_does_not_repair_deadline(self) -> None:
        self.register()
        self.finish_target()
        with closing(_connect(self.db)) as db:
            _, _, registry = _scan(db, self.head)
        registry.capital_results[stable_hash(self.target_policy)]["as_of_ns"] = (
            self.plan["deadline_ns"]+1)
        result = transfer.assess(self.plan, registry, as_of_ns=self.plan["deadline_ns"]+1)
        self.assertIsNone(result["target_report_sha256"])
        self.assertIn("TARGET_MISSING_AT_DEADLINE", result["flags"])

    def passport_policy(self, private: Ed25519PrivateKey) -> dict[str, Any]:
        return {"schema": passport.POLICY, "authority": "RESEARCH_ONLY",
                "transfer_plan_sha256": stable_hash(self.plan),
                "reviewer_key": regret_fixture.key(private), "frozen_ns": self.plan["frozen_ns"],
                "review_by_ns": self.plan["deadline_ns"]+100,
                "expires_ns": self.plan["deadline_ns"]+200}

    def test_independent_passport_and_external_signature(self) -> None:
        self.register()
        private = Ed25519PrivateKey.generate()
        policy = self.passport_policy(private)
        _, self.head = run(self.db, self.head, policy, as_of_ns=self.plan["frozen_ns"])
        self.finish_target()
        self.finalize()
        clock = self.plan["deadline_ns"]
        manifest = {"schema": passport.PREVIEW, "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(policy), "decision": passport.APPROVE}
        receipt, same = run(self.db, self.head, manifest, as_of_ns=clock)
        self.assertEqual(same, self.head)
        manifest.update(schema=passport.FINALIZE,
                        signature=private.sign(passport.signing_bytes(receipt)).hex())
        entry, self.head = run(self.db, self.head, manifest, as_of_ns=clock)
        external = {"trusted_key": policy["reviewer_key"], "expected_policy": stable_hash(policy),
                    "expected_plan": stable_hash(self.plan), "expected_data_class": "SYNTHETIC",
                    "as_of_ns": clock}
        verified = passport.verify_capsule(entry, **external)
        self.assertEqual(verified["decision"], passport.APPROVE)
        self.assertFalse(verified["authorizes_training"])
        self.assertEqual(verify(self.db, self.head)["passport_entries"], 1)
        export, same = run(self.db, self.head, {"schema": passport.EXPORT,
                           "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(policy)},
                           as_of_ns=clock)
        self.assertEqual(export, entry)
        self.assertEqual(same, self.head)
        self.assertNotIn("account_pin", receipt)
        self.assertNotIn("cells", receipt)
        with self.assertRaises(ValueError):
            passport.verify_capsule(entry, **{**external, "as_of_ns": policy["expires_ns"]})
        with self.assertRaises(ValueError):
            passport.verify_capsule(entry, **{**external, "expected_data_class":
                                               "DECLARED_EXTERNAL_PAPER"})
        with self.assertRaises(ValueError):
            passport.verify_capsule(entry, **{**external, "trusted_key": regret_fixture.key(
                Ed25519PrivateKey.generate())})
        altered = deepcopy(entry)
        altered["receipt"]["authorizes_orders"] = True
        with self.assertRaises(ValueError):
            passport.verify_capsule(altered, **external)
        with self.assertRaisesRegex(ValueError, "finalized"):
            run(self.db, self.head, manifest, as_of_ns=clock)

    def test_failed_transfer_cannot_receive_acceptance(self) -> None:
        self.register()
        private = Ed25519PrivateKey.generate()
        policy = self.passport_policy(private)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            append(self.db, self.head, {**policy, "reviewer_key": self.target_policy["witness_key"]})
        _, self.head = run(self.db, self.head, policy, as_of_ns=self.plan["frozen_ns"])
        self.finalize()
        manifest = {"schema": passport.PREVIEW, "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(policy), "decision": passport.APPROVE}
        clock = self.plan["deadline_ns"]
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            run(self.db, self.head, manifest, as_of_ns=clock)
        manifest["decision"] = passport.REJECT
        receipt, _ = run(self.db, self.head, manifest, as_of_ns=clock)
        manifest.update(schema=passport.FINALIZE,
                        signature=private.sign(passport.signing_bytes(receipt)).hex())
        result, self.head = run(self.db, self.head, manifest, as_of_ns=clock)
        self.assertEqual(result["receipt"]["decision"], passport.REJECT)

    def test_forged_result_cannot_append(self) -> None:
        self.register()
        with closing(_connect(self.db)) as db:
            _, _, registry = _scan(db, self.head)
        result = transfer.assess(self.plan, registry, as_of_ns=self.plan["deadline_ns"])
        result["flags"] = []
        result["status"] = transfer.PASS
        result["report_sha256"] = stable_hash({k: v for k, v in result.items()
                                              if k != "report_sha256"})
        with self.assertRaisesRegex(ValueError, "replay differs"):
            append(self.db, self.head, result)


def scenario_manifest() -> dict[str, Any]:
    positions = [{"instrument": "AAA", "quantity": 10, "initial_price_microusd": 100},
                 {"instrument": "BBB", "quantity": -5, "initial_price_microusd": 100}]
    shocks = [{"instrument": "AAA", "return_from_initial_ppm": -200_000,
               "liquidatable_quantity": 5, "liquidation_cost_ppm": 10_000,
               "residual_haircut_ppm": 100_000},
              {"instrument": "BBB", "return_from_initial_ppm": 200_000,
               "liquidatable_quantity": 5, "liquidation_cost_ppm": 10_000,
               "residual_haircut_ppm": 100_000}]
    return {"schema": stress.INPUT, "authority": "RESEARCH_ONLY", "cash_microusd": 500,
            "positions": positions, "max_drawdown_ppm": 300_000,
            "max_gross_exposure_ppm": 3_000_000, "max_concentration_ppm": 800_000,
            "minimum_liquidation_coverage_ppm": 900_000,
            "scenarios": [{"scenario": "a"*32, "steps": [{"elapsed_ns": 1, "shocks": shocks}]},
                          {"scenario": "b"*32, "steps": [{"elapsed_ns": 1,
                                                         "shocks": deepcopy(shocks)}]}]}


class TestPortfolioStress(unittest.TestCase):
    def test_joint_long_short_shock_exact_arithmetic(self) -> None:
        report = stress.simulate(scenario_manifest(), head=GENESIS, as_of_ns=1)
        row = report["scenarios"][0]["path"][0]
        self.assertEqual(Fraction(**row["marked_equity_microusd"]), 700)
        self.assertEqual(Fraction(**row["liquidation_friction_microusd"]), 50)
        self.assertEqual(Fraction(**row["liquidation_adjusted_equity_microusd"]), 650)
        self.assertEqual(Fraction(**row["drawdown_ppm"]), 300_000)
        self.assertIn("LIQUIDATION_LOSS_BREACH", report["flags"])
        self.assertIn("LIQUIDITY_COVERAGE_BREACH", report["flags"])
        self.assertFalse(report["certifies_capital_preservation"])

    def test_incomplete_duplicate_and_boolean_rejected(self) -> None:
        for kind in ("missing", "duplicate", "bool"):
            m = scenario_manifest()
            shocks = m["scenarios"][0]["steps"][0]["shocks"]
            if kind == "missing":
                shocks.pop()
            elif kind == "duplicate":
                shocks[1]["instrument"] = "AAA"
            else:
                shocks[0]["liquidatable_quantity"] = True
            with self.assertRaises(ValueError):
                stress.simulate(m, head=GENESIS, as_of_ns=1)

    def test_path_peak_and_absolute_shocks(self) -> None:
        m = scenario_manifest()
        first = deepcopy(m["scenarios"][0]["steps"][0])
        first["shocks"][0]["return_from_initial_ppm"] = 500_000
        first["shocks"][1]["return_from_initial_ppm"] = 0
        m["scenarios"][0]["steps"][0]["elapsed_ns"] = 2
        m["scenarios"][0]["steps"].insert(0, first)
        result = stress.simulate(m, head=GENESIS, as_of_ns=1)
        self.assertEqual(Fraction(**result["worst_mark_drawdown_ppm"]), Fraction(1_600_000, 3))
