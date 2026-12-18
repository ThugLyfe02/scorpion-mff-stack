from unittest import TestCase

from scorpion.apex_futures import Contract
from scorpion.options_futures_review import JointStressPolicy, review_joint_stress
from scorpion.options_king_campaign import FuturesResearchCandidate


class TestJointStressReview(TestCase):
    def test_stress_aggregation_no_hedge_credit(self) -> None:
        candidate = FuturesResearchCandidate("MNQ", 1, "fixture")
        contract = Contract("MNQ", "MNQH2027", 100, 5000, 75)
        policy = JointStressPolicy(10_000, 7_000, 100_000, 2)
        outcome = review_joint_stress(
            candidate, contract, policy, now_ms=500, horizon_ms=1500,
            quantity=1, adverse_ticks=30, margin_per_contract_cents=50_000,
            existing_options_stress_cents=4000, existing_futures_stress_cents=500,
            existing_futures_margin_cents=30_000,
        )
        self.assertTrue(outcome.admitted_for_review)
        self.assertEqual(outcome.futures_stress_cents, 1650)
        self.assertEqual(outcome.joint_stress_cents, 6150)
        self.assertEqual(outcome.authority, "RESEARCH_ONLY")

    def test_joint_and_margin_caps_and_roll_window(self) -> None:
        candidate = FuturesResearchCandidate("MES", -1, "fixture")
        contract = Contract("MES", "MESH2027", 100, 5000, 75)

        def evaluate(policy: JointStressPolicy, horizon: int = 1000) -> str:
            return review_joint_stress(
                candidate, contract, policy, now_ms=500, horizon_ms=horizon,
                quantity=1, adverse_ticks=20, margin_per_contract_cents=50_000,
                existing_options_stress_cents=4000, existing_futures_stress_cents=500,
                existing_futures_margin_cents=30_000,
            ).reason

        self.assertEqual(evaluate(JointStressPolicy(6000, 5000, 100000, 2)),
                         "JOINT_STRESS_LIMIT")
        self.assertEqual(evaluate(JointStressPolicy(10000, 5000, 70000, 2)),
                         "MARGIN_LIMIT")
        self.assertEqual(evaluate(JointStressPolicy(10000, 5000, 100000, 2), 4500),
                         "CONTRACT_WINDOW_MISMATCH")
