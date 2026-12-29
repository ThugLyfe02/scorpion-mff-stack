from __future__ import annotations

import copy
import unittest
from dataclasses import replace
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import hive_campaign_authority as auth
from scorpion import hive_fill_truth as truth
from scorpion.hive_fastlane_bundle import digest

T = 1_800_000_000_000_000_000


class Fixture:
    """Deterministic, public synthetic keys. Never use outside test fixtures."""

    def __init__(self) -> None:
        self.keys = {
            role: Ed25519PrivateKey.from_private_bytes(bytes([i]) * 32)
            for i, role in enumerate(auth.ROLES, 1)
        }
        self.policy = auth.Policy(
            "fixture", "a" * 64, "SYNTHETIC", T, T + 1000,
            *(self.keys[role].public_key().public_bytes_raw().hex() for role in auth.ROLES),
        )
        self.plan = truth.Plan(self.policy.account_pin, "SYNTHETIC", T + 1, T + 100, 20, (
            truth.Intent("A", "X", "EQUITY", "BUY", 2, 100, 110, T + 10, T + 90),
        ))
        self.owner = self.sign("OWNER", auth.owner_payload(self.policy, self.plan, T + 2))
        self.witness = self.sign("ENROLLMENT_WITNESS", auth.enrollment_payload(
            self.policy, self.plan, self.owner, T + 3,
        ))
        self.enrollment_pin = digest(self.witness)
        self.enrollment_record = auth.enrollment_review(
            self.policy, self.policy.pin, self.plan, self.owner, self.witness, as_of_ns=T + 4,
        )
        self.record_pin = digest(self.enrollment_record)
        self.native = truth.Observation(self.policy.account_pin, "NATIVE", T + 101, (
            truth.Fill("F", "A", "X", "BUY", 1, 105, T + 30),
        ), (truth.Terminal("A", "CANCELLED", 1, T + 50),))
        self.independent = replace(self.native, source="INDEPENDENT")
        self.native_envelope = self.observe(self.native)
        self.independent_envelope = self.observe(self.independent)

    def sign(self, role: auth.Role, payload: dict[str, object]) -> dict[str, object]:
        return {
            "payload": payload,
            "signature": self.keys[role].sign(auth.signing_bytes(role, payload)).hex(),
        }

    def observe(self, observation: truth.Observation, *, signed: int = T + 102,
                role: auth.Role | None = None) -> dict[str, object]:
        p = auth.observation_payload(self.policy, self.plan, self.enrollment_pin,
                                     observation, signed)
        return self.sign(role or observation.source, p)

    def qualify(self, **changes: Any) -> dict[str, object]:
        values: dict[str, Any] = {
            "policy": self.policy, "trusted_pin": self.policy.pin, "plan": self.plan,
            "owner": self.owner, "witness": self.witness, "expected_enrollment": self.enrollment_pin,
            "enrollment_record": self.enrollment_record, "expected_record": self.record_pin,
            "native": self.native, "native_envelope": self.native_envelope,
            "independent": self.independent, "independent_envelope": self.independent_envelope,
            "as_of_ns": T + 103,
        }
        values.update(changes)
        return auth.qualify(**values)


class CampaignAuthorityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.f = Fixture()

    def test_prospective_enrollment_and_signed_reconciliation(self) -> None:
        f = self.f
        enrollment = auth.enrollment_review(f.policy, f.policy.pin, f.plan, f.owner, f.witness,
                                            as_of_ns=T + 4)
        self.assertEqual(enrollment["enrollment_sha256"], f.enrollment_pin)
        result = f.qualify()
        self.assertEqual(result["disposition"], "SIGNED_DECLARED_FILL_REVIEW")
        self.assertIs(result["configured_signatures_verified"], True)
        self.assertIs(result["broker_identity_authenticated"], False)
        self.assertIs(result["authorizes_orders"], False)
        self.assertIs(result["authorizes_training"], False)
        pin = result.pop("review_sha256")
        self.assertEqual(pin, digest(result))

    def test_enrollment_is_prospective(self) -> None:
        f = self.f
        for clock in (T + 2, T + 10):
            with self.subTest(clock=clock), self.assertRaises(ValueError):
                auth.enrollment_review(f.policy, f.policy.pin, f.plan, f.owner, f.witness,
                                       as_of_ns=clock)
        late = f.sign("ENROLLMENT_WITNESS", auth.enrollment_payload(
            f.policy, f.plan, f.owner, T + 10,
        ))
        with self.assertRaises(ValueError):
            f.qualify(witness=late, expected_enrollment=digest(late))

    def test_distinct_roles_and_policy_pin(self) -> None:
        f = self.f
        with self.assertRaises(ValueError):
            replace(f.policy, independent_key=f.policy.native_key)
        for changes in ({"trusted_pin": "f" * 64}, {"expected_enrollment": "f" * 64},
                        {"policy": replace(f.policy, campaign_id="other")}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                f.qualify(**changes)

    def test_prospective_receipt_pin_and_reproduction(self) -> None:
        f = self.f
        with self.assertRaises(ValueError):
            f.qualify(expected_record="f" * 64)
        modified = {**f.enrollment_record, "review_as_of_ns": T + 5}
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            f.qualify(enrollment_record=modified, expected_record=digest(modified))
        wrong = {**f.enrollment_record, "authorizes_orders": True}
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            f.qualify(enrollment_record=wrong, expected_record=digest(wrong))

    def test_swapped_signer_and_cross_role_replay(self) -> None:
        f = self.f
        for envelope in (f.native_envelope, f.observe(f.independent, role="NATIVE")):
            with self.assertRaises(ValueError):
                f.qualify(independent_envelope=envelope)

    def test_tampered_envelope_and_observation(self) -> None:
        f = self.f
        changed = copy.deepcopy(f.native_envelope)
        payload = changed["payload"]
        assert isinstance(payload, dict)
        payload["signed_ns"] = T + 103
        with self.assertRaises(ValueError):
            f.qualify(native_envelope=changed)
        altered = replace(f.native, fills=(replace(f.native.fills[0], price=106),))
        with self.assertRaises(ValueError):
            f.qualify(native=altered)
        with self.assertRaises(ValueError):
            f.qualify(native_envelope={**f.native_envelope, "unexpected": True})

    def test_signed_after_observation_and_before_expiry(self) -> None:
        f = self.f
        for when in (T + 100, T + 104, T + 121):
            with self.subTest(when=when), self.assertRaises(ValueError):
                f.qualify(native_envelope=f.observe(f.native, signed=when))
        with self.assertRaises(ValueError):
            f.qualify(as_of_ns=T + 1001)

    def test_agreeing_signatures_do_not_override_economic_rejection(self) -> None:
        f = self.f
        bad = replace(f.native, fills=(replace(f.native.fills[0], price=111),))
        other = replace(bad, source="INDEPENDENT")
        result = f.qualify(native=bad, independent=other, native_envelope=f.observe(bad),
                           independent_envelope=f.observe(other))
        self.assertEqual(result["disposition"], "FILL_REVIEW_REFUSED")
        self.assertTrue(result["configured_signatures_verified"])
        self.assertFalse(result["authorizes_orders"])

    def test_no_fill_evidence_even_with_valid_signatures(self) -> None:
        f = self.f
        empty = replace(f.native, fills=(), terminal=(replace(f.native.terminal[0], filled=0),))
        other = replace(empty, source="INDEPENDENT")
        result = f.qualify(native=empty, independent=other, native_envelope=f.observe(empty),
                           independent_envelope=f.observe(other))
        self.assertEqual(result["disposition"], "FILL_REVIEW_REFUSED")

    def test_policy_scope_refuses_other_account_and_data_class(self) -> None:
        f = self.f
        for plan in (replace(f.plan, account_pin="b" * 64),
                     replace(f.plan, data_class="DECLARED_PAPER")):
            with self.assertRaises(ValueError):
                f.qualify(plan=plan)


def synthetic_report() -> dict[str, object]:
    fixture = Fixture()
    report = fixture.qualify()
    if report["disposition"] != "SIGNED_DECLARED_FILL_REVIEW":
        raise RuntimeError("synthetic campaign authority refused")
    return report


if __name__ == "__main__":
    unittest.main()
