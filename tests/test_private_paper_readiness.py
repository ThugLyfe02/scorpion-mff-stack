import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scorpion.private_paper_readiness import credential, readiness, reserve_report

GOOD_CHECKS = dict.fromkeys((
    "account_admitted", "broker_clock_fresh", "stream_subscription_acknowledged",
    "positions_empty", "working_orders_empty", "history_empty", "storage_patch_known",
), True)
GOOD_METADATA = {
    "authority": "METADATA_ONLY", "status": "CATALOG_RETURNED",
    "authorizes_download": False, "verifies_live_entitlement": False,
    "purchase_limit_usd": 0, "datasets": ["OPRA.PILLAR", "GLBX.MDP3"],
}


async def good_broker() -> dict[str, object]:
    return {"authority": "READ_ONLY", "checks": GOOD_CHECKS}


async def good_data() -> dict[str, object]:
    return GOOD_METADATA


class TestPrivatePaperReadiness(TestCase):
    def test_success_cannot_authorize_or_certify_execution(self) -> None:
        report = asyncio.run(readiness(good_broker, good_data))
        self.assertTrue(report["opening_readiness_checks_passed"])
        self.assertEqual(report["blockers"], [])
        for field in ("authorizes_orders", "authorizes_download", "certifies_live_entitlement",
                      "certifies_independent_identity", "certifies_execution"):
            self.assertIs(report[field], False)

    def test_independent_fault_and_secret_redaction(self) -> None:
        async def fail() -> dict[str, object]:
            raise RuntimeError("LEAK-ME")

        report = asyncio.run(readiness(fail, good_data))
        self.assertFalse(report["opening_readiness_checks_passed"])
        self.assertNotIn("LEAK-ME", repr(report))
        self.assertNotIn("databento_catalog", report["blockers"])  # type: ignore[operator]
        other = asyncio.run(readiness(good_broker, fail))
        self.assertEqual(other["blockers"], ["databento_catalog", "required_datasets_visible"])

    def test_zero_fill_candidate_cannot_override_history(self) -> None:
        async def prior_history() -> dict[str, object]:
            return {"authority": "READ_ONLY", "checks": {**GOOD_CHECKS, "history_empty": False},
                    "zero_fill_history_candidate": {"history_sha256": "private"}}

        report = asyncio.run(readiness(prior_history, good_data))
        self.assertTrue(report["history_review_candidate"])
        self.assertEqual(report["blockers"], ["empty_history"])
        self.assertNotIn("private", repr(report).replace("private-paper", ""))

    def test_metadata_authority_and_dataset_allowlist(self) -> None:
        for override in (
            {"authorizes_download": True}, {"purchase_limit_usd": False},
            {"datasets": ["OPRA.PILLAR"]}, {"verifies_live_entitlement": True},
        ):
            async def forged(override=override) -> dict[str, object]:
                return {**GOOD_METADATA, **override}

            report = asyncio.run(readiness(good_broker, forged))
            self.assertFalse(report["opening_readiness_checks_passed"])

    def test_credential_permissions_symlink_and_bounds(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = root / "alpaca-key"
            key.write_text("fixture-key\n")
            key.chmod(0o600)
            self.assertEqual(credential(root, "alpaca-key"), "fixture-key")
            with self.assertRaises(ValueError):
                credential(root, "../alpaca-key")
            key.chmod(0o644)
            with self.assertRaises(ValueError):
                credential(root, "alpaca-key")
            key.chmod(0o600)
            key.write_text("x" * 513)
            with self.assertRaises(ValueError):
                credential(root, "alpaca-key")
            key.unlink()
            key.symlink_to("/etc/passwd")
            with self.assertRaises(OSError):
                credential(root, "alpaca-key")
            key.unlink()
            os.mkfifo(key, 0o600)
            with self.assertRaises(ValueError):
                credential(root, "alpaca-key")

    def test_report_dir_private_and_retention_fails_closed(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertNotEqual(reserve_report(root), reserve_report(root))
            root.chmod(0o755)
            with self.assertRaises(ValueError):
                reserve_report(root)
            root.chmod(0o700)
            old = root / "previous.json"
            old.write_text("must survive")
            with (patch("scorpion.private_paper_readiness._MAX_REPORTS", 1),
                  self.assertRaises(ValueError)):
                reserve_report(root)
            self.assertEqual(old.read_text(), "must survive")
