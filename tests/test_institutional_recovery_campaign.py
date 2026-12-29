from __future__ import annotations

import time
import unittest
from copy import deepcopy
from typing import Any

import test_institutional_encrypted_backup as fixtures
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_recovery_campaign as recovery
from scorpion.institutional_epoch_cli import execute
from scorpion.provenance import stable_hash


class TestRecoveryCampaign(unittest.TestCase):
    def setUp(self) -> None:
        f = self.fixture = fixtures.TestEncryptedBackup()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.report = f.encrypt()
        self.issuer = Ed25519PrivateKey.generate()
        self.observer = Ed25519PrivateKey.generate()
        self.issuer_key = self.issuer.public_key().public_bytes_raw().hex()
        self.host = "2"*64
        self.destination = f.fixture.restored
        receipt = self.report["epoch_verification"]
        common = {"backup_sha256": self.report["backup_sha256"],
                  "backup_report_sha256": self.report["report_sha256"],
                  "seal_sha256": receipt["seal_sha256"], "witness_key": f.fixture.fixture.key,
                  "epoch_report_sha256": receipt["report_sha256"],
                  "admission_sha256": receipt["admission_sha256"],
                  "source_host_sha256": "1"*64, "recovery_host_sha256": self.host,
                  "max_elapsed_ns": 10**10}
        now = time.time_ns()
        self.plan = {"schema": recovery.PLAN, "authority": "RESEARCH_ONLY",
                     "nonce_sha256": "a"*64, "issued_ns": now-10**9,
                     "expires_ns": now+60*10**9,
                     "observer_key": self.observer.public_key().public_bytes_raw().hex(),
                     "cases": [{**common, "mode": mode} for mode in sorted(recovery.MODES)]}

    def sign(self, payload: dict[str, Any], role: str) -> dict[str, Any]:
        key = self.issuer if role == "issuer" else self.observer
        return {"payload": payload, "signature": key.sign(
            recovery.signing_bytes(role, payload)).hex()}

    def signed_plan(self) -> tuple[dict[str, Any], str]:
        plan = self.sign(self.plan, "issuer")
        return plan, stable_hash(plan)

    def case(self, mode: str) -> dict[str, Any]:
        return next(row for row in self.plan["cases"] if row["mode"] == mode)

    def run_case(self, mode: str) -> dict[str, Any]:
        signed, pin = self.signed_plan()
        f = self.fixture
        return recovery.run(signed, pin, self.issuer_key, stable_hash(self.case(mode)),
                            archive=f.encrypted, destination=self.destination, key_file=f.key,
                            policy=f.fixture.fixture.policy, recovery_host=self.host)

    def evaluate(self, reports: list[dict[str, Any]]) -> dict[str, Any]:
        signed, pin = self.signed_plan()
        return recovery.evaluate(signed, pin, self.issuer_key, reports, as_of_ns=time.time_ns())

    def observed(self) -> list[dict[str, Any]]:
        negative = self.run_case("REJECT_WRONG_CIPHERTEXT_PIN")
        self.assertFalse(self.destination.exists())
        positive = self.run_case("RECOVER")
        self.assertTrue(self.destination.exists())
        return [self.sign(row, "observer") for row in (negative, positive)]

    def alter(self, envelope: dict[str, Any], **changes: Any) -> dict[str, Any]:
        row = deepcopy(envelope["payload"])
        row.update(changes)
        row.pop("report_sha256")
        row["report_sha256"] = stable_hash(row)
        return self.sign(row, "observer")

    def test_real_restore_and_negative_control_complete(self) -> None:
        reports = self.observed()
        result = self.evaluate(reports)
        self.assertEqual(result["passed"], 2)
        self.assertEqual(result["status"], "COMPLETE_DECLARED_RECOVERY_EVIDENCE")
        self.assertFalse(result["certifies_recovery_sla"])
        self.assertFalse(result["authorizes_orders"])
        self.assertFalse(result["remote_host_attestation_verified"])
        self.assertEqual(result, recovery.evaluate(*self.signed_plan(), self.issuer_key,
                                                  list(reversed(reports)),
                                                  as_of_ns=result["as_of_ns"]))

    def test_missing_and_failed_remain_in_denominator(self) -> None:
        reports = self.observed()
        result = self.evaluate(reports[:1])
        self.assertEqual((result["registered"], result["observed"], result["passed"]), (2, 1, 1))
        reports[1] = self.alter(reports[1], outcome="FAILED_OR_INDETERMINATE")
        self.assertEqual(self.evaluate(reports)["passed"], 1)

    def test_signed_but_false_report_pin_fails(self) -> None:
        reports = self.observed()
        reports[1] = self.alter(reports[1], backup_report_sha256="f"*64)
        self.assertEqual(self.evaluate(reports)["passed"], 1)

    def test_negative_publication_and_reopen_mismatch(self) -> None:
        reports = self.observed()
        reports[0] = self.alter(reports[0], destination_present=True)
        reports[1] = self.alter(reports[1], reopened_admission_sha256="f"*64)
        self.assertEqual(self.evaluate(reports)["passed"], 0)

    def test_budget_and_clock_failure(self) -> None:
        reports = self.observed()
        reports[0] = self.alter(reports[0], elapsed_ns=10**10+1)
        reports[1] = self.alter(reports[1], finished_ns=self.plan["issued_ns"]-1)
        self.assertEqual(self.evaluate(reports)["passed"], 0)

    def test_external_pin_and_observer_signature(self) -> None:
        signed, _ = self.signed_plan()
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            recovery.evaluate(signed, "0"*64, self.issuer_key, [], as_of_ns=time.time_ns())
        reports = self.observed()
        reports[0]["signature"] = "0"*128
        with self.assertRaisesRegex(ValueError, "signature"):
            self.evaluate(reports)

    def test_duplicate_and_cross_campaign_observations(self) -> None:
        reports = self.observed()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.evaluate([reports[0], reports[0]])
        self.plan["nonce_sha256"] = "b"*64
        with self.assertRaisesRegex(ValueError, "scope"):
            self.evaluate(reports)

    def test_missing_control_and_role_collisions(self) -> None:
        self.plan["cases"][1]["mode"] = self.plan["cases"][0]["mode"]
        with self.assertRaises(ValueError):
            self.evaluate([])
        self.plan["cases"][1]["mode"] = "REJECT_WRONG_CIPHERTEXT_PIN"
        self.plan["observer_key"] = self.issuer_key
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.evaluate([])

    def test_corrupted_backup_records_failure_not_success(self) -> None:
        f = self.fixture
        raw = f.encrypted.read_bytes()
        f.encrypted.write_bytes(raw[:-1])
        observation = self.run_case("RECOVER")
        self.assertEqual(observation["outcome"], "FAILED_OR_INDETERMINATE")
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.evaluate([self.sign(observation, "observer")])["passed"], 0)

    def test_expired_campaign_and_unregistered_host_refuse_before_restore(self) -> None:
        self.plan["expires_ns"] = time.time_ns()-1
        with self.assertRaisesRegex(ValueError, "expired"):
            self.run_case("RECOVER")
        self.plan["expires_ns"] = time.time_ns()+10**9
        signed, pin = self.signed_plan()
        f = self.fixture
        with self.assertRaisesRegex(ValueError, "host"):
            recovery.run(signed, pin, self.issuer_key, stable_hash(self.case("RECOVER")),
                         archive=f.encrypted, destination=self.destination, key_file=f.key,
                         policy=f.fixture.fixture.policy, recovery_host="c"*64)
        self.assertFalse(self.destination.exists())

    def test_policy_substitution_and_capture_role_collision(self) -> None:
        f = self.fixture
        original = f.fixture.fixture.policy
        original["dataset"] = "SUBSTITUTED"
        self.assertEqual(self.run_case("RECOVER")["outcome"], "FAILED_OR_INDETERMINATE")
        original["producer_key"] = self.issuer_key
        with self.assertRaisesRegex(ValueError, "roles"):
            self.run_case("RECOVER")
        self.assertFalse(self.destination.exists())

    def test_manifest_and_destination_no_clobber(self) -> None:
        signed, pin = self.signed_plan()
        f = self.fixture
        manifest = {"schema": "scorpion.recovery-campaign-drill-input.v1",
                    "authority": "RESEARCH_ONLY", "plan": signed, "expected_plan": pin,
                    "issuer_key": self.issuer_key, "case_sha256": stable_hash(self.case("RECOVER")),
                    "archive": str(f.encrypted), "destination": str(self.destination),
                    "key_file": str(f.key), "policy": f.fixture.fixture.policy,
                    "recovery_host": self.host}
        result = execute(manifest, time.time_ns())
        self.assertEqual(result["outcome"], "RECOVERED_AND_REOPENED")
        with self.assertRaises(FileExistsError):
            execute(manifest, time.time_ns())
        summary = execute({"schema": "scorpion.recovery-campaign-evaluate-input.v1",
                           "authority": "RESEARCH_ONLY", "plan": signed, "expected_plan": pin,
                           "issuer_key": self.issuer_key,
                           "observations": [self.sign(result, "observer")]}, time.time_ns())
        self.assertEqual(summary["passed"], 1)
