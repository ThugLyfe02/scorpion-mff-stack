from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import test_institutional_execution_stress as fx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_execution_memory as memory
from scorpion import institutional_execution_regret as regret
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_execution_twin import Scenario
from scorpion.institutional_memory_cli import run
from scorpion.institutional_twin_calibration import calibrate, signing_bytes
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def key(private: Ed25519PrivateKey) -> str:
    return private.public_key().public_bytes_raw().hex()


def signed(private: Ed25519PrivateKey, role: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"payload": payload, "signature": private.sign(signing_bytes(role, payload)).hex()}


class TestExecutionRegret(unittest.TestCase):
    case_start = 1
    campaign = "a"*32
    revision = "b"*64

    def setUp(self) -> None:
        capture = fx.TestExecutionStress()
        capture.case_start = self.case_start
        capture.setUp()
        self.addCleanup(capture.doCleanups)
        self.source = capture.source
        self.clock = fx.T+10_000
        supervisor, observer, archive = (Ed25519PrivateKey.generate() for _ in range(3))
        self.reviewer = Ed25519PrivateKey.generate()
        registered = {"schema": "scorpion.twin-calibration-plan.v1", "authority": "RESEARCH_ONLY",
                      "campaign": self.campaign, "account_pin": "a"*64, "data_class": "SYNTHETIC",
                      "frozen_ns": fx.T, "cases": [
                          {"scenario": s,
                           "client_order_sha256": stable_hash(("client", s["identity"])),
                           "capture_policy_sha256": self.source.policy_pin, "mode": "AGGRESSIVE"}
                          for s in capture.cases]}
        self.parent = {"schema": memory.PLAN, "authority": "RESEARCH_ONLY",
                       "plan": signed(supervisor, "supervisor", registered),
                       "plan_pin": stable_hash(registered), "supervisor_key": key(supervisor),
                       "observer_key": key(observer), "archive_reviewer_key": key(archive),
                       "account_pin": "a"*64, "model_revision_sha256": self.revision}
        obs = {"schema": "scorpion.twin-calibration-observation.v1", "authority": "RESEARCH_ONLY",
               "account_pin": "a"*64, "plan_sha256": stable_hash(registered),
               "data_class": "SYNTHETIC",
               "observed_ns": self.clock, "working_orders": 0, "positions": 0, "orders": []}
        for s in capture.cases:
            case = s["identity"]
            obs["orders"].append({"case": case, "client_order_sha256": stable_hash(("client", case)),
                                  "broker_order_sha256": stable_hash(("broker", case)),
                                  "source_sha256": stable_hash(("observation", case)),
                                  "instrument": s["instrument"], "side": s["side"],
                                  "requested_quantity": 5, "filled_quantity": 4,
                                  "average_price_nano": 101, "submitted_ns": s["decision_ns"]+10,
                                  "terminal_ns": s["decision_ns"]+110, "status": "CANCELED"})
        observation = signed(observer, "observer", obs)
        report = calibrate(self.parent["plan"], observation, plan_pin=self.parent["plan_pin"],
                           supervisor_key=key(supervisor), observer_key=key(observer),
                           account_pin="a"*64,
                           captures={self.source.policy_pin: self.source}, as_of_ns=self.clock)
        review = {"schema": "scorpion.execution-memory-review.v1",
                  "memory_plan_sha256": stable_hash(self.parent),
                  "report_sha256": report["report_sha256"],
                  "reviewed_ns": self.clock+1, "decision": "ADMIT_RESEARCH_DIAGNOSTIC"}
        self.entry = {"schema": memory.RESULT, "authority": "RESEARCH_ONLY",
                      "memory_plan_sha256": stable_hash(self.parent), "observation": observation,
                      "report": report, "archive_review": review,
                      "archive_signature": archive.sign(memory.archive_signing_bytes(review)).hex()}
        self.plan = {"schema": regret.PLAN, "authority": "RESEARCH_ONLY",
                     "memory_plan_sha256": stable_hash(self.parent), "frozen_ns": fx.T,
                     "offsets_ns": [0, 40], "reviewer_key": key(self.reviewer),
                     "max_mean_cost_ppm": 10_000, "max_worst_regret_ppm": 10_000}
        self.replay_clock = self.clock+2
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"asset.db"
        initialize(self.db)

    def derive(self) -> dict[str, Any]:
        return regret.derive(self.plan, self.parent, self.entry,
                             {self.source.policy_pin: self.source},
                             as_of_ns=self.replay_clock)

    def signed_entry(self, report: dict[str, Any]) -> dict[str, Any]:
        review = {"schema": "scorpion.execution-regret-review.v1",
                  "report_sha256": report["report_sha256"], "reviewed_ns": self.replay_clock+1,
                  "decision": "ADMIT_RESEARCH_DIAGNOSTIC"}
        return {"schema": regret.RESULT, "authority": "RESEARCH_ONLY",
                "regret_plan_sha256": stable_hash(self.plan), "report": report, "review": review,
                "signature": self.reviewer.sign(regret.signing_bytes(review)).hex()}

    def test_exact_cost_and_regret(self) -> None:
        result = self.derive()
        self.assertEqual(result["status"], "ECONOMIC_THRESHOLDS_MET_REVIEW_ONLY")
        self.assertEqual(Fraction(**result["mean_paper_cost_ppm"]), 8000)
        self.assertEqual(Fraction(**result["worst_paper_minus_modeled_cost_ppm"]), 6000)
        self.assertEqual(Fraction(**result["rows"][0]["alternatives"][0][
            "paper_minus_modeled_cost_ppm"][0]), -2000)
        self.assertEqual(Fraction(**result["grid"][1]["mean_regret_low_ppm"]), 6000)
        self.assertFalse(result["actual_fees_verified"])
        self.assertFalse(result["authorizes_orders"])

    def test_threshold_gate(self) -> None:
        self.plan["max_mean_cost_ppm"] = 7000
        self.plan["max_worst_regret_ppm"] = 5000
        self.assertEqual(self.derive()["flags"],
                         ["PAPER_COST_THRESHOLD", "WORST_MODELED_REGRET_THRESHOLD"])

    def test_cost_sell_and_unfilled_opportunity(self) -> None:
        case = Scenario("a"*32, "V", "XYZ", fx.T, 10, 100, "SELL", 5, 99, 1000, 1)
        cost = regret._cost(case, 2, 198, Fraction(100), Fraction(98))
        self.assertEqual(cost, (Fraction(4000), Fraction(12000), Fraction(4000)))

    def test_missing_mark_suppresses_aggregates(self) -> None:
        evidence = deepcopy(self.derive()["evidence"])
        evidence[0]["decision_touch"] = evidence[0]["terminal_touch"] = None
        result = regret.resolve(self.plan, self.parent, self.entry, evidence,
                                as_of_ns=self.replay_clock)
        self.assertIsNone(result["mean_paper_cost_ppm"])
        self.assertIsNone(result["worst_paper_minus_modeled_cost_ppm"])

    def test_wrong_original_derivation(self) -> None:
        evidence = deepcopy(self.derive()["evidence"])
        evidence[0]["variants"][0]["derivation_sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "original derivation"):
            regret.resolve(self.plan, self.parent, self.entry, evidence, as_of_ns=self.replay_clock)

    def test_invalid_modeled_price(self) -> None:
        evidence = deepcopy(self.derive()["evidence"])
        evidence[0]["variants"][1]["modeled"][0]["notional_nano"] = 102
        with self.assertRaisesRegex(ValueError, "limit violation"):
            regret.resolve(self.plan, self.parent, self.entry, evidence, as_of_ns=self.replay_clock)

    def test_unchanged_terminal_horizon(self) -> None:
        self.plan["offsets_ns"] = [0, 100]
        with self.assertRaises(ValueError):
            self.derive()

    def test_distinct_reviewer(self) -> None:
        self.plan["reviewer_key"] = self.parent["observer_key"]
        with self.assertRaisesRegex(ValueError, "independent reviewer"):
            self.derive()

    def test_one_shot_registration_and_finalize_cli(self) -> None:
        head = append(self.db, GENESIS, self.parent)
        _, head = run(self.db, head, self.plan, as_of_ns=fx.T)
        with self.assertRaisesRegex(ValueError, "one pre-observation"):
            append(self.db, head, self.plan)
        head = append(self.db, head, self.entry)
        manifest = {"schema": regret.PREVIEW, "authority": "RESEARCH_ONLY",
                    "regret_plan_sha256": stable_hash(self.plan),
                    "replay_as_of_ns": self.replay_clock,
                    "captures": [{"journal": str(self.source.journal), "policy": self.source.policy,
                                  "policy_pin": self.source.policy_pin,
                                  "external_head": self.source.external_head}]}
        report, same = run(self.db, head, manifest, as_of_ns=self.replay_clock)
        self.assertEqual(head, same)
        wrapped = self.signed_entry(report)
        bad = deepcopy(wrapped)
        bad["signature"] = "0"*128
        with self.assertRaisesRegex(ValueError, "signature"):
            append(self.db, head, bad)
        bad = deepcopy(wrapped)
        bad["report"]["mean_paper_cost_ppm"] = None
        with self.assertRaisesRegex(ValueError, "replay"):
            append(self.db, head, bad)
        manifest.update(schema=regret.FINALIZE, review=wrapped["review"],
                        signature=wrapped["signature"])
        final, head = run(self.db, head, manifest, as_of_ns=self.replay_clock+1)
        self.assertEqual(report, final)
        self.assertEqual(verify(self.db, head)["execution_memory_results"], 1)
        self.assertEqual(verify(self.db, head)["execution_regret_results"], 1)
        with self.assertRaisesRegex(ValueError, "finalized"):
            append(self.db, head, wrapped)

    def test_post_observation_registration_denied(self) -> None:
        head = append(self.db, GENESIS, self.parent)
        head = append(self.db, head, self.entry)
        with self.assertRaisesRegex(ValueError, "pre-observation"):
            append(self.db, head, self.plan)
