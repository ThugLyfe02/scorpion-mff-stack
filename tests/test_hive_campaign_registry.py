from __future__ import annotations

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from test_hive_campaign_authority import Fixture, T

from scorpion import hive_campaign_authority as auth
from scorpion import hive_campaign_registry as registry
from scorpion.hive_fastlane_bundle import digest


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "campaigns.db"
        self.scope = registry.Scope("a" * 64, "SYNTHETIC")
        self.genesis = registry.initialize(self.path, self.scope)
        self.f = Fixture()

    def enroll(self, *, expected: str | None = None,
               fixture: Fixture | None = None) -> dict[str, Any]:
        f = fixture or self.f
        return registry.enroll(self.path, self.scope, expected or self.genesis,
                               f.policy, f.policy.pin, f.plan, f.owner, f.witness,
                               as_of_ns=T + 4)

    def close(self, enrollment: dict[str, Any], **changes: Any) -> dict[str, object]:
        f = self.f
        arguments: dict[str, Any] = {
            "path": self.path, "scope": self.scope, "expected_head": enrollment["head"],
            "policy": f.policy, "trusted_policy": f.policy.pin, "plan": f.plan,
            "owner": f.owner, "witness": f.witness,
            "enrollment_record": enrollment["enrollment_record"],
            "native": f.native, "native_envelope": f.native_envelope,
            "independent": f.independent, "independent_envelope": f.independent_envelope,
            "as_of_ns": T + 103,
        }
        arguments.update(changes)
        return registry.close(**arguments)

    def test_full_lifecycle_and_restart(self) -> None:
        self.assertEqual(registry.audit(self.path, self.scope, self.genesis)["entries"], 0)
        enrolled = self.enroll()
        a = registry.audit(self.path, self.scope, enrolled["head"])
        self.assertEqual((a["enrolled"], a["unclosed"], a["unique_order_claims"]), (1, 1, 1))
        closed = self.close(enrolled)
        report = registry.audit(self.path, self.scope, str(closed["head"]))
        self.assertEqual((report["entries"], report["closed"], report["unclosed"]), (2, 1, 0))
        self.assertEqual(report["signed_declared_fill_reviews"], 1)
        self.assertIs(report["global_uniqueness_verified"], False)
        self.assertIs(report["raw_evidence_replayed"], False)
        with self.assertRaisesRegex(ValueError, "already closed"):
            self.close(enrolled, expected_head=closed["head"])

    def test_refused_economics_is_terminal_record(self) -> None:
        enrolled = self.enroll()
        f = self.f
        bad = replace(f.native, fills=(replace(f.native.fills[0], price=111),))
        other = replace(bad, source="INDEPENDENT")
        closed = self.close(enrolled, native=bad, independent=other,
                            native_envelope=f.observe(bad), independent_envelope=f.observe(other))
        r = registry.audit(self.path, self.scope, str(closed["head"]))
        self.assertEqual(r["refused"], 1)
        self.assertEqual(r["signed_declared_fill_reviews"], 0)
        with self.assertRaisesRegex(ValueError, "already closed"):
            self.close(enrolled, expected_head=closed["head"])

    def test_duplicate_and_renamed_order_cannot_enroll(self) -> None:
        enrolled = self.enroll()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.enroll(expected=enrolled["head"])
        f = Fixture()
        f.policy = replace(f.policy, campaign_id="newcampaign")
        f.plan = replace(f.plan, intents=(replace(f.plan.intents[0], reference=99),))
        f.owner = f.sign("OWNER", auth.owner_payload(f.policy, f.plan, T + 2))
        f.witness = f.sign("ENROLLMENT_WITNESS", auth.enrollment_payload(
            f.policy, f.plan, f.owner, T + 3,
        ))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.enroll(expected=enrolled["head"], fixture=f)
        self.assertEqual(registry.audit(self.path, self.scope, enrolled["head"])["entries"], 1)

    def test_stale_head_and_invalid_signature_do_not_mutate(self) -> None:
        enrolled = self.enroll()
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            self.enroll()
        changed = {**self.f.native_envelope, "signature": "0" * 128}
        with self.assertRaises(ValueError):
            self.close(enrolled, native_envelope=changed)
        self.assertEqual(registry.audit(self.path, self.scope, enrolled["head"])["unclosed"], 1)
        with self.assertRaises(ValueError):
            self.close(enrolled, enrollment_record={**enrolled["enrollment_record"], "x": 1})
        self.assertEqual(registry.audit(self.path, self.scope, enrolled["head"])["entries"], 1)

    def test_two_writers_same_head_only_one_succeeds(self) -> None:
        def attempt() -> str | None:
            try:
                return str(self.enroll()["head"])
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
        heads = [h for h in results if h is not None]
        self.assertEqual(len(heads), 1)
        self.assertEqual(registry.audit(self.path, self.scope, heads[0])["enrolled"], 1)

    def test_tamper_and_rollback_detected(self) -> None:
        enrolled = self.enroll()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE registry_entries SET payload=? WHERE seq=1", (b"{}",))
        with self.assertRaises(ValueError):
            registry.audit(self.path, self.scope, enrolled["head"])
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM registry_entries")
        with self.assertRaisesRegex(ValueError, "head mismatch"):
            registry.audit(self.path, self.scope, enrolled["head"])

    def test_scope_separation_and_no_replace(self) -> None:
        with self.assertRaises(FileExistsError):
            registry.initialize(self.path, self.scope)
        with self.assertRaisesRegex(ValueError, "scope mismatch"):
            registry.audit(self.path, replace(self.scope, namespace_sha256="b" * 64), self.genesis)
        different = registry.Scope("a" * 64, "DECLARED_PAPER")
        with self.assertRaisesRegex(ValueError, "separate registries"):
            registry.enroll(self.path, different, self.genesis, self.f.policy,
                            self.f.policy.pin, self.f.plan, self.f.owner, self.f.witness,
                            as_of_ns=T + 4)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            registry.audit(self.path, self.scope, self.genesis)

    def test_stored_receipt_is_original_not_caller_substitution(self) -> None:
        enrolled = self.enroll()
        new_receipt = auth.enrollment_review(self.f.policy, self.f.policy.pin, self.f.plan,
                                             self.f.owner, self.f.witness, as_of_ns=T + 5)
        self.assertNotEqual(digest(new_receipt), enrolled["enrollment_record_sha256"])
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            self.close(enrolled, enrollment_record=new_receipt)

    def test_retention_complete_roster_and_no_replacement(self) -> None:
        enrolled = self.enroll()
        closed = self.close(enrolled)
        head = str(closed["head"])
        folder = Path(self.folder.name) / "receipts"
        folder.mkdir(mode=0o700)
        with self.assertRaises(OSError):
            registry.audit_artifacts(self.path, self.scope, head, folder)
        receipt = enrolled["enrollment_record"]
        review = closed["review"]
        assert isinstance(review, dict)
        receipt_path = registry.retain(folder, receipt, digest(receipt))
        self.assertEqual(registry.retain(folder, receipt, digest(receipt)), receipt_path)
        with self.assertRaises(OSError):
            registry.audit_artifacts(self.path, self.scope, head, folder)
        review_path = registry.retain(folder, review, digest(review))
        result = registry.audit_artifacts(self.path, self.scope, head, folder)
        self.assertEqual((result["enrollment_receipts"], result["closure_receipts"]), (1, 1))
        self.assertIs(result["external_storage_verified"], False)
        review_path.write_text("{}")
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            registry.audit_artifacts(self.path, self.scope, head, folder)
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            registry.retain(folder, review, digest(review))

    def test_symlink_rejected(self) -> None:
        link = self.path.with_name("link.db")
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            registry.audit(link, self.scope, self.genesis)
        with self.assertRaises(FileExistsError):
            registry.initialize(link, self.scope)


def synthetic_report() -> dict[str, object]:
    f = Fixture()
    scope = registry.Scope("a" * 64, "SYNTHETIC")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "fixture.db"
        genesis = registry.initialize(path, scope)
        e = registry.enroll(path, scope, genesis, f.policy, f.policy.pin, f.plan,
                            f.owner, f.witness, as_of_ns=T + 4)
        record = e["enrollment_record"]
        assert isinstance(record, dict)
        c = registry.close(path, scope, str(e["head"]), f.policy, f.policy.pin, f.plan,
                           f.owner, f.witness, record, f.native, f.native_envelope,
                           f.independent, f.independent_envelope, as_of_ns=T + 103)
        result = registry.audit(path, scope, str(c["head"]))
        artifacts = Path(tmp) / "receipts"
        artifacts.mkdir(mode=0o700)
        review = c["review"]
        assert isinstance(review, dict)
        registry.retain(artifacts, record, digest(record))
        registry.retain(artifacts, review, digest(review))
        result["retention"] = registry.audit_artifacts(path, scope, str(c["head"]), artifacts)
        if result["closed"] != 1 or result["signed_declared_fill_reviews"] != 1:
            raise RuntimeError("registry synthetic review refused")
        return result


if __name__ == "__main__":
    unittest.main()
