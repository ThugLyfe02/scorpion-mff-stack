from __future__ import annotations

import hashlib
import os
import unittest
from typing import Any
from unittest.mock import patch

import test_institutional_capture_epoch as fixtures

from scorpion import institutional_encrypted_backup as backup
from scorpion.institutional_capture_spool import verify
from scorpion.institutional_epoch_cli import execute
from scorpion.provenance import stable_hash


class TestEncryptedBackup(unittest.TestCase):
    def setUp(self) -> None:
        f = self.fixture = fixtures.TestCaptureEpoch()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.epoch_report = f.export()
        self.encrypted = f.root/"epoch.encrypted"
        self.key = f.root/"backup.key"
        self.key.write_bytes(os.urandom(32))
        self.key.chmod(0o600)
        self.options = {"expected_seal": stable_hash(f.sealed),
                        "witness_key": f.fixture.key, "as_of_ns": f.clock}

    def encrypt(self) -> dict[str, Any]:
        return backup.encrypt(self.fixture.archive, self.encrypted, self.key, **self.options)

    def pin(self) -> str:
        return hashlib.sha256(self.encrypted.read_bytes()).hexdigest()

    def check(self, pin: str | None = None) -> dict[str, Any]:
        return backup.verify(self.encrypted, self.key, expected_backup=pin or self.pin(),
                             **self.options)

    def restore(self, pin: str | None = None) -> dict[str, Any]:
        return backup.restore(self.encrypted, self.fixture.restored, self.key,
                              expected_backup=pin or self.pin(), **self.options)

    def test_roundtrip_and_exact_journal_report(self) -> None:
        report = self.encrypt()
        self.assertEqual(report, self.check())
        self.assertEqual(report, self.restore())
        self.assertEqual(report["epoch_verification"], self.epoch_report)
        self.assertEqual(report["backup_sha256"], self.pin())
        self.assertFalse(report["authorizes_orders"])
        self.assertFalse(report["authorizes_redistribution"])
        self.assertFalse(report["authorizes_deletion"])
        f = self.fixture.fixture
        self.assertEqual(verify(f.path, f.policy, f.pin, f.heads[4], self.fixture.clock),
                         verify(self.fixture.restored, f.policy, f.pin, f.heads[4],
                                self.fixture.clock))
        self.assertNotIn(self.fixture.archive.read_bytes()[:100], self.encrypted.read_bytes())
        self.assertEqual(self.encrypted.stat().st_mode & 0o777, 0o600)

    def test_fresh_salt_produces_different_ciphertext(self) -> None:
        first = self.encrypt()
        other = self.fixture.root/"other.encrypted"
        second = backup.encrypt(self.fixture.archive, other, self.key, **self.options)
        self.assertNotEqual(first["backup_sha256"], second["backup_sha256"])
        self.assertEqual(first["epoch_verification"], second["epoch_verification"])

    def test_wrong_key_and_wrong_pin_do_not_publish(self) -> None:
        self.encrypt()
        correct = self.key.read_bytes()
        self.key.write_bytes(os.urandom(32))
        with self.assertRaisesRegex(ValueError, "authentication"):
            self.restore()
        self.key.write_bytes(correct)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.restore("0"*64)
        self.assertFalse(self.fixture.restored.exists())

    def test_tamper_truncate_trailing_and_terminal_tag(self) -> None:
        self.encrypt()
        raw = self.encrypted.read_bytes()
        tamper = bytearray(raw)
        tamper[backup.HEADER_BYTES+5] ^= 1
        bad_terminal = raw[:-1]+bytes([raw[-1]^1])
        for candidate in (bytes(tamper), raw[:-1], raw[:-20], raw+b"x", bad_terminal):
            with self.subTest(length=len(candidate)):
                self.encrypted.write_bytes(candidate)
                with self.assertRaises(ValueError):
                    self.restore()
                self.assertFalse(self.fixture.restored.exists())
                self.assertEqual(list(self.fixture.root.glob(".epoch-restore-*")), [])

    def test_multi_frame_reorder_duplicate_and_roundtrip(self) -> None:
        with patch.object(backup, "CHUNK", 128):
            self.encrypt()
            raw = self.encrypted.read_bytes()
            self.assertEqual(self.check()["epoch_verification"], self.epoch_report)
            start = backup.HEADER_BYTES
            frame = 4+128+backup.TAG_BYTES
            a, b = raw[start:start+frame], raw[start+frame:start+2*frame]
            for middle in (b+a, a+a):
                self.encrypted.write_bytes(raw[:start]+middle+raw[start+2*frame:])
                with self.assertRaisesRegex(ValueError, "authentication"):
                    self.restore()
                self.assertFalse(self.fixture.restored.exists())
            self.encrypted.write_bytes(raw)
            self.assertEqual(self.restore()["epoch_verification"], self.epoch_report)

    def test_frame_size_and_plaintext_bounds(self) -> None:
        self.encrypt()
        raw = self.encrypted.read_bytes()
        offset = backup.HEADER_BYTES
        self.encrypted.write_bytes(raw[:offset]+(backup.CHUNK+1).to_bytes(4, "big")
                                   +raw[offset+4:])
        with self.assertRaisesRegex(ValueError, "frame bound"):
            self.restore()
        self.encrypted.write_bytes(raw)
        with patch.object(backup, "MAX_PLAINTEXT", 10), self.assertRaisesRegex(
                ValueError, "frame bound"):
            self.restore()
        self.assertFalse(self.fixture.restored.exists())

    def test_invalid_plaintext_never_published(self) -> None:
        f = self.fixture
        f.archive.write_bytes(f.archive.read_bytes()+b"bad\n")
        with self.assertRaisesRegex(ValueError, "trailing"):
            self.encrypt()
        self.assertFalse(self.encrypted.exists())
        self.assertEqual(list(f.root.glob(".epoch-encrypted-*")), [])

    def test_no_clobber_and_private_key_permissions(self) -> None:
        self.encrypt()
        prior = self.encrypted.read_bytes()
        with self.assertRaises(FileExistsError):
            self.encrypt()
        self.assertEqual(self.encrypted.read_bytes(), prior)
        self.restore()
        with self.assertRaises(FileExistsError):
            self.restore()
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            self.check()
        self.key.chmod(0o600)
        alias = self.fixture.root/"alias.key"
        alias.symlink_to(self.key)
        with self.assertRaises(OSError):
            backup.verify(self.encrypted, alias, expected_backup=self.pin(), **self.options)

    def test_seal_and_witness_independently_required(self) -> None:
        self.encrypt()
        options = dict(self.options)
        options["expected_seal"] = "1"*64
        with self.assertRaisesRegex(ValueError, "seal mismatch"):
            backup.verify(self.encrypted, self.key, expected_backup=self.pin(), **options)
        options = dict(self.options)
        options["witness_key"] = "1"*64
        with self.assertRaisesRegex(ValueError, "witness signature"):
            backup.verify(self.encrypted, self.key, expected_backup=self.pin(), **options)

    def test_manifest_encrypt_verify_restore_and_reject_extra_keys(self) -> None:
        f = self.fixture
        manifest = {"schema": "scorpion.capture-epoch-encrypt-input.v1",
                    "authority": "RESEARCH_ONLY", "archive": str(f.archive),
                    "destination": str(self.encrypted), "key_file": str(self.key),
                    "expected_seal": self.options["expected_seal"],
                    "witness_key": self.options["witness_key"]}
        report = execute(manifest, f.clock)
        manifest.update(schema="scorpion.capture-epoch-encrypted-verify-input.v1",
                        archive=str(self.encrypted), expected_backup=report["backup_sha256"])
        del manifest["destination"]
        self.assertEqual(report, execute(manifest, f.clock))
        manifest["secret"] = "not allowed"
        with self.assertRaises(ValueError):
            execute(manifest, f.clock)
        del manifest["secret"]
        manifest.update(schema="scorpion.capture-epoch-encrypted-restore-input.v1",
                        destination=str(f.restored))
        self.assertEqual(report, execute(manifest, f.clock))
