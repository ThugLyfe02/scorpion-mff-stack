from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

import test_institutional_capture_checkpoint as fixtures
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_capture_epoch as epoch
from scorpion.institutional_capture_spool import initialize, verify
from scorpion.institutional_epoch_cli import execute
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash

T = fixtures.T


class TestCaptureEpoch(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = fixtures.TestCaptureCheckpoint()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        f.commit(f.authorization(4))
        self.root = f.path.parent
        self.archive = self.root/"epoch.jsonl"
        self.restored = self.root/"restored.db"
        self.clock = T+20000
        self.sealed = self.signed(f.path, f.policy, f.pin, f.heads[4], T+10000, GENESIS)

    def signed(self, path: Path, policy: dict[str, Any], pin: str, head: str,
               clock: int, predecessor: str) -> dict[str, Any]:
        payload = epoch.preview(path, policy, pin, head, sealed_ns=clock, predecessor=predecessor)
        signature = self.fixture.witness.sign(epoch.signing_bytes(payload)).hex()
        return {"payload": payload, "signature": signature}

    def export(self) -> dict[str, Any]:
        return epoch.export(self.fixture.path, self.archive, self.fixture.policy, self.sealed,
                            expected_seal=stable_hash(self.sealed), witness_key=self.fixture.key,
                            as_of_ns=self.clock)

    def check(self) -> dict[str, Any]:
        return epoch.verify_archive(self.archive, expected_seal=stable_hash(self.sealed),
                                    witness_key=self.fixture.key, as_of_ns=self.clock)

    def restore(self) -> dict[str, Any]:
        return epoch.restore(self.archive, self.restored, expected_seal=stable_hash(self.sealed),
                             witness_key=self.fixture.key, as_of_ns=self.clock)

    def test_roundtrip_exact_replay_and_no_clobber(self) -> None:
        exported = self.export()
        self.assertEqual(exported, self.check())
        self.assertEqual(exported, self.restore())
        self.assertEqual(exported["records"], 4)
        f = self.fixture
        observed = verify(self.restored, f.policy, f.pin, f.heads[4], self.clock)
        self.assertEqual(observed["report_sha256"], exported["admission_sha256"])
        self.assertEqual(verify(f.path, f.policy, f.pin, f.heads[4], self.clock), observed)
        self.assertFalse(exported["authorizes_deletion"])
        self.assertFalse(exported["authorizes_redistribution"])
        with self.assertRaises(FileExistsError):
            self.restore()
        with self.assertRaises(FileExistsError):
            self.export()

    def test_truncated_archive_no_partial_restored_journal(self) -> None:
        self.export()
        raw = self.archive.read_bytes()
        self.archive.write_bytes(raw[:-5])
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(self.restored.exists())
        self.assertEqual(list(self.root.glob(".epoch-restore-*")), [])

    def test_trailing_data_and_tampered_signed_payload(self) -> None:
        self.export()
        raw = self.archive.read_bytes()
        self.archive.write_bytes(raw+b"junk\n")
        with self.assertRaisesRegex(ValueError, "trailing"):
            self.check()
        lines = raw.splitlines()
        lines[1] = lines[1].replace(b'"bid_nano":99', b'"bid_nano":98')
        self.archive.write_bytes(b"\n".join(lines)+b"\n")
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(self.restored.exists())

    def test_external_pin_signature_and_key_separation(self) -> None:
        self.export()
        with self.assertRaisesRegex(ValueError, "external epoch seal mismatch"):
            epoch.verify_archive(self.archive, expected_seal="1"*64, witness_key=self.fixture.key,
                                 as_of_ns=self.clock)
        another = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        with self.assertRaisesRegex(ValueError, "witness signature"):
            epoch.verify_archive(self.archive, expected_seal=stable_hash(self.sealed),
                                 witness_key=another, as_of_ns=self.clock)
        with self.assertRaisesRegex(ValueError, "distinct"):
            epoch.verify_archive(self.archive, expected_seal=stable_hash(self.sealed),
                                 witness_key=self.fixture.policy["producer_key"], as_of_ns=self.clock)

    def test_elapsed_epoch_and_stale_capture_head(self) -> None:
        f = self.fixture
        with self.assertRaises(ValueError):
            epoch.preview(f.path, f.policy, f.pin, f.heads[4],
                          sealed_ns=T+9999, predecessor=GENESIS)
        with self.assertRaisesRegex(ValueError, "checkpoint conflict"):
            epoch.preview(f.path, f.policy, f.pin, f.heads[2],
                          sealed_ns=T+10000, predecessor=GENESIS)

    def test_wrong_signed_admission_refuses_export(self) -> None:
        wrong = deepcopy(self.sealed)
        wrong["payload"]["records"] = 5
        wrong["signature"] = self.fixture.witness.sign(epoch.signing_bytes(wrong["payload"])).hex()
        with self.assertRaisesRegex(ValueError, "disagrees"):
            epoch.export(self.fixture.path, self.archive, self.fixture.policy, wrong,
                         expected_seal=stable_hash(wrong), witness_key=self.fixture.key,
                         as_of_ns=self.clock)
        self.assertFalse(self.archive.exists())

    def second(self, *, start: int, predecessor: str) -> tuple[Path, str]:
        policy = deepcopy(self.fixture.policy)
        policy.update(valid_from_ns=start, valid_until_ns=T+15000)
        pin = stable_hash(policy)
        source = self.root/"second.db"
        initialize(source, policy, pin)
        signed = self.signed(source, policy, pin, GENESIS, T+15000, predecessor)
        archive = self.root/"second.jsonl"
        epoch.export(source, archive, policy, signed, expected_seal=stable_hash(signed),
                     witness_key=self.fixture.key, as_of_ns=self.clock)
        return archive, stable_hash(signed)

    def test_epoch_chain_retains_gap_and_empty_epoch(self) -> None:
        self.export()
        first = stable_hash(self.sealed)
        second, tip = self.second(start=T+10011, predecessor=first)
        result = epoch.audit_chain([(self.archive, first), (second, tip)],
                                   witness_key=self.fixture.key, expected_tip=tip,
                                   as_of_ns=self.clock)
        self.assertEqual(result["declared_gap_ns"], 10)
        self.assertEqual(result["epochs"][1]["records"], 0)
        self.assertFalse(result["market_coverage_complete"])
        with self.assertRaisesRegex(ValueError, "tip mismatch"):
            epoch.audit_chain([(self.archive, first)], witness_key=self.fixture.key,
                              expected_tip=tip, as_of_ns=self.clock)

    def test_epoch_chain_refuses_overlap_even_with_valid_seal(self) -> None:
        self.export()
        first = stable_hash(self.sealed)
        second, tip = self.second(start=T+9999, predecessor=first)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            epoch.audit_chain([(self.archive, first), (second, tip)],
                              witness_key=self.fixture.key, expected_tip=tip,
                              as_of_ns=self.clock)

    def test_wrong_predecessor_and_symlink_archive(self) -> None:
        self.export()
        first = stable_hash(self.sealed)
        second, tip = self.second(start=T+10001, predecessor=GENESIS)
        with self.assertRaisesRegex(ValueError, "predecessor"):
            epoch.audit_chain([(self.archive, first), (second, tip)],
                              witness_key=self.fixture.key, expected_tip=tip,
                              as_of_ns=self.clock)
        alias = self.root/"alias.jsonl"
        alias.symlink_to(self.archive)
        with self.assertRaises(OSError):
            epoch.verify_archive(alias, expected_seal=first, witness_key=self.fixture.key,
                                 as_of_ns=self.clock)

    def test_cli_preview_and_restore(self) -> None:
        f = self.fixture
        manifest = {"schema": "scorpion.capture-epoch-preview-input.v1",
                    "authority": "RESEARCH_ONLY", "journal": str(f.path), "policy": f.policy,
                    "policy_pin": f.pin, "expected_head": f.heads[4],
                    "predecessor_seal_sha256": GENESIS}
        result = execute(manifest, T+10000)
        self.assertEqual(result["seal_payload"], self.sealed["payload"])
        self.export()
        result = execute({"schema": "scorpion.capture-epoch-restore-input.v1",
                          "authority": "RESEARCH_ONLY", "archive": str(self.archive),
                          "destination": str(self.restored), "witness_key": f.key,
                          "expected_seal": stable_hash(self.sealed)}, self.clock)
        self.assertEqual(result, self.check())
        self.assertTrue(self.restored.exists())

    def test_header_cannot_replace_pinned_policy(self) -> None:
        self.export()
        lines = self.archive.read_bytes().splitlines()
        header = json.loads(lines[0])
        header["policy"]["dataset"] = "OTHER"
        lines[0] = canonical_json(header).encode()
        self.archive.write_bytes(b"\n".join(lines)+b"\n")
        with self.assertRaisesRegex(ValueError, "policy pin"):
            self.check()
