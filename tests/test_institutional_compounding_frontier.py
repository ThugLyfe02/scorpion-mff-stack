from __future__ import annotations

import sqlite3
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any
from unittest.mock import patch

import test_institutional_execution_transfer as transfer_fixture
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_execution_transfer as transfer
from scorpion import institutional_learning_inbox as inbox
from scorpion import institutional_research_frontier as frontier
from scorpion import institutional_solvency_twin as solvency
from scorpion import institutional_transfer_passport as passport
from scorpion.institutional_asset_journal import Registry
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash


def key(private: Ed25519PrivateKey) -> str:
    return private.public_key().public_bytes_raw().hex()


class TestReceiver(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"inbox.db"
        self.reviewer, self.admin = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.plan, self.policy_pin = "a"*64, "b"*64
        self.policy = {"schema": inbox.POLICY, "authority": "RESEARCH_ONLY", "receiver": "a"*32,
                       "revocation_key": key(self.admin), "valid_from_ns": 1, "valid_until_ns": 100,
                       "trusted_plans": [{"plan_sha256": self.plan, "data_class": "SYNTHETIC",
                                         "passport_policy_sha256": self.policy_pin,
                                         "reviewer_key": key(self.reviewer)}]}
        self.pin = stable_hash(self.policy)
        inbox.initialize(self.path, self.policy, self.pin)
        self.receipt = {"schema": "scorpion.transfer-passport-receipt.v1",
                        "authority": "RESEARCH_ONLY", "policy_sha256": self.policy_pin,
                        "transfer_plan_sha256": self.plan, "transfer_report_sha256": "c"*64,
                        "source_policy_sha256": "d"*64, "target_policy_sha256": "e"*64,
                        "data_class": "SYNTHETIC", "transfer_status": transfer.PASS,
                        "negative_findings_sha256": stable_hash([]),
                        "reviewed_ns": 5, "expires_ns": 90, "decision": passport.APPROVE,
                        "authorizes_orders": False, "authorizes_training": False,
                        "authorizes_model_promotion": False}

    def admission(self, clock: int = 10) -> dict[str, Any]:
        capsule = {"schema": passport.ENTRY, "authority": "RESEARCH_ONLY",
                   "receipt": self.receipt,
                   "signature": self.reviewer.sign(passport.signing_bytes(self.receipt)).hex()}
        return {"schema": inbox.ADMIT, "authority": "RESEARCH_ONLY",
                "policy_sha256": self.pin, "admitted_ns": clock, "capsule": capsule}

    def revocation(self, clock: int = 20) -> dict[str, Any]:
        r = {"schema": "scorpion.learning-inbox-revocation-receipt.v1",
             "policy_sha256": self.pin, "plan_sha256": self.plan, "revoked_ns": clock,
             "reason_sha256": stable_hash("review withdrawn")}
        return {"schema": inbox.REVOKE, "authority": "RESEARCH_ONLY", "receipt": r,
                "signature": self.admin.sign(inbox.signing_bytes(r)).hex()}

    def append(self, head: str, row: dict[str, Any], clock: int) -> str:
        return inbox.append(self.path, self.policy, self.pin, head, row, as_of_ns=clock)

    def report(self, head: str, clock: int) -> dict[str, Any]:
        return inbox.report(self.path, self.policy, self.pin, head, as_of_ns=clock)

    def test_receipt_replay_expiry_revocation_and_stale_head(self) -> None:
        head = self.append(GENESIS, self.admission(), 10)
        self.assertEqual(self.report(head, 10)["entries"][0]["status"], passport.APPROVE)
        self.assertEqual(self.report(head, 90)["entries"][0]["status"], "EXPIRED")
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            self.report(GENESIS, 10)
        with self.assertRaisesRegex(ValueError, "duplicated"):
            self.append(head, self.admission(11), 11)
        next_head = self.append(head, self.revocation(), 20)
        self.assertEqual(self.report(next_head, 20)["entries"][0]["status"], "REVOKED")
        with self.assertRaisesRegex(ValueError, "clock"):
            self.report(next_head, 19)
        self.assertFalse(self.report(next_head, 20)["authorizes_training"])

    def test_preemptive_revocation_and_wrong_signature(self) -> None:
        row = self.revocation()
        row["signature"] = self.reviewer.sign(inbox.signing_bytes(row["receipt"])).hex()
        with self.assertRaisesRegex(ValueError, "signature"):
            self.append(GENESIS, row, 20)
        head = self.append(GENESIS, self.revocation(), 20)
        with self.assertRaisesRegex(ValueError, "revoked"):
            self.append(head, self.admission(21), 21)

    def test_authority_class_pins_and_clock(self) -> None:
        for field, value in (("authorizes_orders", True), ("data_class", "DECLARED_EXTERNAL_PAPER"),
                             ("policy_sha256", "f"*64)):
            original = self.receipt[field]
            self.receipt[field] = value
            with self.assertRaises(ValueError):
                self.append(GENESIS, self.admission(), 10)
            self.receipt[field] = original
        with self.assertRaisesRegex(ValueError, "clock binding"):
            self.append(GENESIS, self.admission(), 11)
        with self.assertRaises(ValueError):
            self.append(GENESIS, self.admission(90), 90)
        self.assertEqual(self.report(GENESIS, 10)["entries"][0]["status"], "NOT_RECEIVED")

    def test_stored_trust_and_tampering(self) -> None:
        head = self.append(GENESIS, self.admission(), 10)
        changed = deepcopy(self.policy)
        changed["receiver"] = "c"*32
        with self.assertRaisesRegex(ValueError, "stored trust"):
            inbox.report(self.path, changed, stable_hash(changed), head, as_of_ns=10)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE inbox SET payload=?", (canonical_json(self.admission(11)).encode(),))
        with self.assertRaisesRegex(ValueError, "chain integrity"):
            self.report(head, 11)


class TestSolvency(unittest.TestCase):
    def setUp(self) -> None:
        self.broker, self.ledger = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.positions = [
            {"instrument": "EQ", "asset_class": "EQUITY", "quantity": 10,
             "multiplier": 1, "mark_microusd": 100, "maintenance_per_unit_microusd": 10},
            {"instrument": "FUT", "asset_class": "FUTURE", "quantity": -2,
             "multiplier": 10, "mark_microusd": 100, "maintenance_per_unit_microusd": 100},
            {"instrument": "OPT", "asset_class": "OPTION", "quantity": 1,
             "multiplier": 100, "mark_microusd": 5, "maintenance_per_unit_microusd": 50},
        ]
        self.base = {"schema": "scorpion.solvency-snapshot.v1", "authority": "RESEARCH_ONLY",
                     "account_pin": "a"*64, "data_class": "SYNTHETIC", "observed_ns": 9,
                     "source_sha256": "b"*64, "cash_microusd": 1000, "equity_microusd": 2500,
                     "working_orders": 0, "positions": self.positions}
        def scenario(ident: str, prices: list[int], financing: int) -> dict[str, Any]:
            marks = []
            for row, p in zip(self.positions, prices, strict=True):
                marks.append({"instrument": row["instrument"], "mark_microusd": p,
                              "maintenance_per_unit_microusd": row["maintenance_per_unit_microusd"],
                              "liquidatable_quantity": abs(row["quantity"]),
                              "liquidation_cost_per_unit_microusd": 1,
                              "residual_haircut_per_unit_microusd": 2})
            return {"scenario": ident*32, "steps": [{"elapsed_ns": 1,
                     "cumulative_financing_microusd": financing, "marks": marks}]}
        self.scenarios = [scenario("a", [90, 110, 4], 10), scenario("b", [110, 90, 6], 0)]
        self.policy = {"schema": "scorpion.solvency-twin-policy.v1", "authority": "RESEARCH_ONLY",
                       "account_pin": "a"*64, "data_class": "SYNTHETIC",
                       "broker_observer_key": key(self.broker),
                       "ledger_reconciler_key": key(self.ledger), "frozen_ns": 1,
                       "max_snapshot_age_ns": 5, "max_snapshot_skew_ns": 1,
                       "max_drawdown_ppm": 500_000, "minimum_margin_headroom_microusd": 100,
                       "minimum_liquidity_ppm": 1_000_000, "minimum_adverse_price_move_ppm": 100_000,
                       "scenario_sha256": stable_hash(self.scenarios)}

    def manifest(self, changes: dict[str, Any] | None = None) -> dict[str, Any]:
        self.policy["scenario_sha256"] = stable_hash(self.scenarios)
        broker = deepcopy(self.base)
        ledger = {**deepcopy(self.base), "source_sha256": "c"*64, **(changes or {})}
        return {"schema": solvency.INPUT, "authority": "RESEARCH_ONLY", "policy": self.policy,
                "policy_sha256": stable_hash(self.policy), "scenarios": self.scenarios,
                "broker_snapshot": {"payload": broker, "signature": self.broker.sign(
                    solvency.signing_bytes("BROKER_OBSERVER", broker)).hex()},
                "ledger_snapshot": {"payload": ledger, "signature": self.ledger.sign(
                    solvency.signing_bytes("INTERNAL_RECONCILER", ledger)).hex()}}

    def assess(self, changes: dict[str, Any] | None = None) -> dict[str, Any]:
        return solvency.assess(self.manifest(changes), head=GENESIS, as_of_ns=10)

    def test_exact_equity_option_future_financing_and_margin(self) -> None:
        r = self.assess()
        self.assertEqual(r["status"], "DECLARED_SCENARIO_LIMITS_MET")
        row = r["scenarios"][0]["path"][0]
        # Initial cash 1000; equity 900; future variation -200; option 400;
        # financing -10; friction 13; declared maintenance 350.
        self.assertEqual(Fraction(**row["equity_microusd"]), 2090)
        self.assertEqual(Fraction(**row["margin_headroom_microusd"]), 1727)
        self.assertFalse(r["broker_authenticity_verified"])

    def test_reconciliation_suppresses_metrics(self) -> None:
        result = self.assess({"cash_microusd": 999})
        self.assertEqual(result["scenarios"], [])
        self.assertIn("RECONCILIATION_MISMATCH", result["flags"])
        self.assertIsNone(result["worst_margin_headroom_microusd"])
        result = self.assess({"source_sha256": "b"*64})
        self.assertIn("SHARED_DECLARED_SOURCE", result["flags"])

    def test_risk_flags_and_coverage(self) -> None:
        self.scenarios[0]["steps"][0]["marks"][1]["maintenance_per_unit_microusd"] = 10_000
        self.scenarios[0]["steps"][0]["marks"][2]["liquidatable_quantity"] = 0
        r = self.assess()
        self.assertIn("STRESSED_MARGIN_HEADROOM", r["flags"])
        self.assertIn("STRESSED_UNIT_LIQUIDITY", r["flags"])
        self.scenarios[0]["steps"] = deepcopy(self.scenarios[1]["steps"])
        r = self.assess()
        self.assertIn("DUPLICATE_SCENARIO_PATH", r["flags"])
        self.assertIn("INSUFFICIENT_ADVERSE_SCENARIO_COVERAGE", r["flags"])

    def test_paired_hypothetical_reduction_uses_same_marks_and_fee(self) -> None:
        m = {"schema": solvency.COMPARE_INPUT, "authority": "RESEARCH_ONLY",
             "baseline": self.manifest(),
             "alternatives": [{"alternative": "f"*32, "reductions": [
                 {"instrument": r["instrument"], "remaining_quantity": 0,
                  "unwind_cost_per_unit_microusd": 1} for r in self.positions]}]}
        result = solvency.compare(m, head=GENESIS, as_of_ns=10)
        alternative = result["alternatives"][0]
        self.assertEqual(alternative["initial_declared_unwind_cost_microusd"], 13)
        first = alternative["paths"][0]["path"][0]
        self.assertEqual(Fraction(**first["hypothetical_equity_microusd"]), 2477)
        self.assertEqual(Fraction(**first["paired_headroom_delta_microusd"]), 750)
        self.assertFalse(result["authorizes_orders"])
        m["alternatives"][0]["reductions"][1]["remaining_quantity"] = 1
        with self.assertRaises(ValueError):
            solvency.compare(m, head=GENESIS, as_of_ns=10)

    def test_counterfactual_refuses_unreconciled_base(self) -> None:
        m = {"schema": solvency.COMPARE_INPUT, "authority": "RESEARCH_ONLY",
             "baseline": self.manifest({"cash_microusd": 99}),
             "alternatives": [{"alternative": "f"*32, "reductions": []}]}
        r = solvency.compare(m, head=GENESIS, as_of_ns=10)
        self.assertEqual(r["status"], "BASE_RECONCILIATION_REQUIRED")
        self.assertEqual(r["alternatives"], [])

    def test_signature_freshness_scenario_binding(self) -> None:
        m = self.manifest()
        m["broker_snapshot"]["payload"]["cash_microusd"] += 1
        with self.assertRaisesRegex(ValueError, "signature"):
            solvency.assess(m, head=GENESIS, as_of_ns=10)
        with self.assertRaises(ValueError):
            solvency.assess(self.manifest(), head=GENESIS, as_of_ns=30)
        m = self.manifest()
        m["scenarios"][0]["steps"][0]["marks"][0]["mark_microusd"] += 1
        with self.assertRaisesRegex(ValueError, "commitment"):
            solvency.assess(m, head=GENESIS, as_of_ns=10)


class TestResearchFrontier(unittest.TestCase):
    def setUp(self) -> None:
        fixture = transfer_fixture.TestTransfer()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fx = fixture

    def test_capacity_abstains_on_sparse_grid_and_scope(self) -> None:
        manifest = {"schema": frontier.CAPACITY_INPUT, "authority": "RESEARCH_ONLY",
                    "anchor_policy_sha256": stable_hash(self.fx.source.policy), "sizes": [5, 10],
                    "spread_cutpoints_ppm": [10_000, 30_000], "min_cases_per_size": 2,
                    "min_cohorts_per_size": 2, "max_worst_cost_ppm": 1_000_000, "min_fill_ppm": 0}
        result, same = run(self.fx.db, self.fx.head, manifest, as_of_ns=self.fx.plan["frozen_ns"])
        self.assertEqual(same, self.fx.head)
        cell = result["liquidity_cells"][0]
        self.assertIsNone(cell["highest_contiguous_observed_size"])
        self.assertIn("SPARSE_SIZE_SUPPORT", cell["size_cells"][0]["flags"])
        self.assertEqual(cell["size_cells"][1]["cases"], 0)
        self.assertFalse(result["actual_capacity_verified"])

    def test_contiguous_prefix_no_jump_over_unobserved_size(self) -> None:
        # Controlled decoded registry fixture; result economics not asserted authentic.
        registry = Registry()
        policy = self.fx.source.policy
        a, b = "1"*64, "2"*64
        registry.capital_policies = {a: policy, b: policy}
        registry.capital_results = {a: {"status": transfer.CAPITAL_PASS},
                                    b: {"status": transfer.CAPITAL_PASS}}
        samples = [(Fraction(10), Fraction(900_000)), (Fraction(20), Fraction(950_000))]
        cells = {("XYZ", "BUY", "AGGRESSIVE", 5, 1): samples,
                 ("XYZ", "BUY", "AGGRESSIVE", 15, 1): samples}
        manifest = {"schema": frontier.CAPACITY_INPUT, "authority": "RESEARCH_ONLY",
                    "anchor_policy_sha256": a, "sizes": [5, 10, 15],
                    "spread_cutpoints_ppm": [10_000], "min_cases_per_size": 2,
                    "min_cohorts_per_size": 2, "max_worst_cost_ppm": 100, "min_fill_ppm": 800_000}
        with patch.object(transfer, "_cells", side_effect=[
            (cells, {"h1"}, {"p1"}, 0), (cells, {"h2"}, {"p2"}, 0)]):
            result = frontier.capacity(registry, manifest, head=GENESIS, as_of_ns=1)
        cell = result["liquidity_cells"][0]
        self.assertEqual(cell["highest_contiguous_observed_size"], 5)
        self.assertFalse(cell["size_cells"][2]["within_supported_prefix"])
        with patch.object(transfer, "_cells", side_effect=[
            (cells, {"h1"}, {"p1"}, 0), (cells, {"h1"}, {"p2"}, 0)]):
            result = frontier.capacity(registry, manifest, head=GENESIS, as_of_ns=1)
        self.assertIn("SHARED_CAPTURE_LINEAGE", result["flags"])
        self.assertIsNone(result["liquidity_cells"][0]["highest_contiguous_observed_size"])

    def test_real_synthetic_workflow_export_to_durable_receiver(self) -> None:
        f = self.fx
        f.register()
        reviewer = Ed25519PrivateKey.generate()
        policy = f.passport_policy(reviewer)
        _, f.head = run(f.db, f.head, policy, as_of_ns=f.plan["frozen_ns"])
        f.finish_target()
        f.finalize()
        clock = f.plan["deadline_ns"]
        manifest = {"schema": passport.PREVIEW, "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(policy), "decision": passport.APPROVE}
        receipt, _ = run(f.db, f.head, manifest, as_of_ns=clock)
        manifest.update(schema=passport.FINALIZE,
                        signature=reviewer.sign(passport.signing_bytes(receipt)).hex())
        capsule, f.head = run(f.db, f.head, manifest, as_of_ns=clock)
        admin = Ed25519PrivateKey.generate()
        local = {"schema": inbox.POLICY, "authority": "RESEARCH_ONLY", "receiver": "f"*32,
                 "revocation_key": key(admin), "valid_from_ns": clock-1,
                 "valid_until_ns": clock+300,
                 "trusted_plans": [{"plan_sha256": stable_hash(f.plan), "data_class": "SYNTHETIC",
                                   "passport_policy_sha256": stable_hash(policy),
                                   "reviewer_key": key(reviewer)}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"receiver.db"
            pin = stable_hash(local)
            inbox.initialize(path, local, pin)
            head = inbox.append(path, local, pin, GENESIS, {
                "schema": inbox.ADMIT, "authority": "RESEARCH_ONLY", "policy_sha256": pin,
                "admitted_ns": clock, "capsule": capsule}, as_of_ns=clock)
            status = inbox.report(path, local, pin, head, as_of_ns=clock)
            self.assertEqual(status["entries"][0]["status"], passport.APPROVE)
            self.assertEqual(status["entries"][0]["receipt_sha256"], stable_hash(receipt))

    def test_genealogy_retains_negative_research(self) -> None:
        self.fx.register()
        self.fx.finalize()
        manifest = {"schema": frontier.GENEALOGY_INPUT, "authority": "RESEARCH_ONLY",
                    "account_pin": self.fx.source.policy["account_pin"], "data_class": "SYNTHETIC"}
        result, same = run(self.fx.db, self.fx.head, manifest, as_of_ns=self.fx.plan["deadline_ns"])
        self.assertEqual(same, self.fx.head)
        self.assertEqual(result["unique_declared_failure_patterns"], 1)
        self.assertEqual(result["negative_findings"], {"TARGET_MISSING_AT_DEADLINE": 1})
        self.assertEqual(len(result["declared_transfer_edges"]), 1)
        self.assertFalse(result["cycle_detected"])
        self.assertFalse(result["authorizes_training"])
