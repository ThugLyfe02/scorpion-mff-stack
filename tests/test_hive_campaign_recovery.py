from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import unittest
import warnings
import zipfile
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from test_hive_campaign_authority import Fixture, T

from scorpion import hive_campaign_recovery as recovery
from scorpion import hive_campaign_registry as registry
from scorpion.hive_fastlane_bundle import canonical, digest


class RecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "registry.db"
        self.receipts = self.root / "receipts"
        self.receipts.mkdir(mode=0o700)
        self.scope = registry.Scope("a" * 64, "SYNTHETIC")
        self.genesis = registry.initialize(self.db, self.scope)
        f = Fixture()
        e = registry.enroll(self.db, self.scope, self.genesis, f.policy, f.policy.pin,
                            f.plan, f.owner, f.witness, as_of_ns=T + 4)
        record = e["enrollment_record"]
        assert isinstance(record, dict)
        self.record = registry.retain(self.receipts, record, digest(record))
        self.enrolled = str(e["head"])
        c = registry.close(self.db, self.scope, self.enrolled, f.policy, f.policy.pin,
                           f.plan, f.owner, f.witness, record, f.native, f.native_envelope,
                           f.independent, f.independent_envelope, as_of_ns=T + 103)
        report = c["review"]
        assert isinstance(report, dict)
        self.review = registry.retain(self.receipts, report, digest(report))
        self.head = str(c["head"])
        self.archive = self.root / "backup.zip"

    def backup(self) -> str:
        result = recovery.backup(self.db, self.receipts, self.scope, self.head, self.archive)
        self.assertEqual(result["entries"], 2)
        return str(result["archive_sha256"])

    def rewrite(self, mutate: object) -> str:
        # Deliberately alter a ZIP and consent to its new outer hash, to exercise
        # structural and independent head checks beyond the archive digest.
        with zipfile.ZipFile(self.archive) as z:
            data = {name: z.read(name) for name in z.namelist()}
        assert callable(mutate)
        mutate(data)
        with zipfile.ZipFile(self.archive, "w", compression=zipfile.ZIP_STORED) as z:
            for name, raw in data.items():
                z.writestr(name, raw)
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def test_restore_after_source_loss(self) -> None:
        pin = self.backup()
        self.db.unlink()
        self.record.unlink()
        self.review.unlink()
        out = self.root / "restored"
        result = recovery.restore(self.archive, pin, self.scope, self.head, out)
        self.assertTrue(result["restored_integrity_verified"])
        self.assertFalse(result["external_storage_verified"])
        self.assertEqual(result["retained_receipts"], 2)
        self.assertEqual(registry.audit(out / "registry.db", self.scope, self.head)["closed"], 1)
        self.assertTrue((out / "restore-receipt.json").is_file())

    def test_wrong_head_scope_and_archive_pin(self) -> None:
        pin = self.backup()
        out = self.root / "restore"
        for archive_pin, scope, head in (
            ("0" * 64, self.scope, self.head),
            (pin, replace(self.scope, namespace_sha256="b" * 64), self.head),
            (pin, self.scope, self.enrolled),
        ):
            with self.subTest(head=head), self.assertRaises(ValueError):
                recovery.restore(self.archive, archive_pin, scope, head, out)
            self.assertFalse(out.exists())

    def test_missing_receipt_refuses_backup(self) -> None:
        self.review.unlink()
        with self.assertRaises(OSError):
            self.backup()
        self.assertFalse(self.archive.exists())

    def test_existing_archive_and_destination_never_replaced(self) -> None:
        pin = self.backup()
        before = self.archive.read_bytes()
        with self.assertRaises(FileExistsError):
            self.backup()
        self.assertEqual(before, self.archive.read_bytes())
        out = self.root / "existing"
        out.mkdir(mode=0o700)
        sentinel = out / "sentinel"
        sentinel.write_text("keep")
        with self.assertRaises(FileExistsError):
            recovery.restore(self.archive, pin, self.scope, self.head, out)
        self.assertEqual(sentinel.read_text(), "keep")

    def test_extra_member_and_duplicate_member(self) -> None:
        self.backup()
        pin = self.rewrite(lambda data: data.update({"../outside": b"x"}))
        out = self.root / "out"
        with self.assertRaises(ValueError):
            recovery.restore(self.archive, pin, self.scope, self.head, out)
        self.assertFalse(out.exists())
        self.archive.unlink()
        self.backup()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(self.archive, "a") as z:
                z.writestr("manifest.json", b"{}")
        pin = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            recovery.restore(self.archive, pin, self.scope, self.head, out)

    def test_resealed_missing_receipt_detected_after_extract(self) -> None:
        self.backup()

        def mutate(data: dict[str, bytes]) -> None:
            name = next(n for n in data if n.startswith("receipts/"))
            del data[name]
            manifest = json.loads(data["manifest.json"])
            del manifest["files"][name]
            data["manifest.json"] = canonical(manifest)

        pin = self.rewrite(mutate)
        out = self.root / "out"
        with self.assertRaisesRegex(ValueError, "roster"):
            recovery.restore(self.archive, pin, self.scope, self.head, out)
        self.assertFalse(out.exists())

    def test_resealed_corrupt_database_refused(self) -> None:
        self.backup()

        def mutate(data: dict[str, bytes]) -> None:
            corrupt = self.root / "corrupt.db"
            corrupt.write_bytes(data["registry.db"])
            with sqlite3.connect(corrupt) as db:
                db.execute("DELETE FROM registry_entries WHERE seq=2")
            data["registry.db"] = corrupt.read_bytes()
            manifest = json.loads(data["manifest.json"])
            manifest["files"]["registry.db"] = hashlib.sha256(data["registry.db"]).hexdigest()
            data["manifest.json"] = canonical(manifest)

        pin = self.rewrite(mutate)
        out = self.root / "out"
        with self.assertRaises(ValueError):
            recovery.restore(self.archive, pin, self.scope, self.head, out)
        self.assertFalse(out.exists())

    def test_compressed_member_and_symlink_refused(self) -> None:
        self.backup()
        link = self.root / "link.zip"
        link.symlink_to(self.archive)
        pin = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with self.assertRaises(OSError):
            recovery.restore(link, pin, self.scope, self.head, self.root / "out")
        with zipfile.ZipFile(self.archive) as z:
            members = {n: z.read(n) for n in z.namelist()}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, raw in members.items():
                z.writestr(name, raw)
        self.archive.write_bytes(buffer.getvalue())
        pin = hashlib.sha256(buffer.getvalue()).hexdigest()
        with self.assertRaises(ValueError):
            recovery.restore(self.archive, pin, self.scope, self.head, self.root / "out")


def synthetic_report() -> dict[str, object]:
    test = RecoveryTests("test_restore_after_source_loss")
    test.setUp()
    try:
        pin = test.backup()
        test.db.unlink()
        test.record.unlink()
        test.review.unlink()
        return recovery.restore(test.archive, pin, test.scope, test.head, test.root / "restored")
    finally:
        test.doCleanups()


if __name__ == "__main__":
    unittest.main()
