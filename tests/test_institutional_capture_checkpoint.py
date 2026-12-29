from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.institutional_capture_checkpoint import apply, propose, publish_receipt, signing_bytes
from scorpion.institutional_capture_continuity import assess
from scorpion.institutional_capture_spool import POLICY, SEGMENT, initialize, verify
from scorpion.institutional_capture_spool import signing_bytes as capture_signing_bytes
from scorpion.institutional_compounding_cli import execute
from scorpion.institutional_flow import Quote
from scorpion.institutional_twin_calibration import CaptureSource
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash

T = 1_700_000_000_000_000_000


class TestCaptureCheckpoint(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        root.chmod(0o700)
        self.spool = root/"spool"
        self.spool.mkdir(mode=0o700)
        self.receipts = root/"receipts"
        self.receipts.mkdir(mode=0o700)
        self.producer = Ed25519PrivateKey.generate()
        self.reviewer = Ed25519PrivateKey.generate()
        self.witness = Ed25519PrivateKey.generate()
        self.key = self.witness.public_key().public_bytes_raw().hex()
        self.policy = {"schema": POLICY, "authority": "NORMALIZED_RESEARCH_ONLY",
                       "data_class": "SYNTHETIC", "dataset": "TEST", "stream": "V",
                       "instrument": "XYZ",
                       "producer_key": self.producer.public_key().public_bytes_raw().hex(),
                       "reviewer_key": self.reviewer.public_key().public_bytes_raw().hex(),
                       "entitlement_reference_sha256": "f"*64, "valid_from_ns": T,
                       "valid_until_ns": T+10000, "max_lag_ns": 100, "max_records": 32}
        self.pin = stable_hash(self.policy)
        self.path = root/"worker.db"
        self.mirror = root/"witness.db"
        initialize(self.path, self.policy, self.pin)
        initialize(self.mirror, self.policy, self.pin)
        self.heads = [GENESIS]
        for i in range(1, 5):
            event = Quote("XYZ", T+i*100, T+i*100+1, 99, 101, 10, 10)
            data = [{"source_id": stable_hash(("event", i)), "kind": "QUOTE",
                     "data": asdict(event)}]
            seg = {"schema": SEGMENT, "policy_sha256": self.pin, "sequence": i,
                   "parent": self.heads[-1], "created_ns": event.known_ns,
                   "first_record": i, "records": data, "normalized_sha256": stable_hash(data)}
            review = {"segment_sha256": stable_hash(seg), "reviewed_ns": event.known_ns+1,
                      "decision": "ADMIT_NORMALIZED_RESEARCH", "policy_sha256": self.pin}
            env = {"segment": seg, "review": review,
                   "producer_signature": self.producer.sign(
                       capture_signing_bytes("producer", seg)).hex(),
                   "reviewer_signature": self.reviewer.sign(
                       capture_signing_bytes("reviewer", review)).hex()}
            path = self.spool/f"segment-{i:08d}.json"
            path.write_text(canonical_json(env))
            path.chmod(0o600)
            self.heads.append(stable_hash(("scorpion.capture-link.v1", self.heads[-1], env)))

    def authorization(self, count: int = 2, prior: str = GENESIS,
                      issued: int = T+500) -> dict[str, Any]:
        payload = propose(self.mirror, self.spool, self.policy, self.pin,
                          prior_head=prior, issued_ns=issued, expires_ns=issued+100,
                          segments=count)
        return {"payload": payload, "signature": self.witness.sign(signing_bytes(payload)).hex()}

    def commit(self, envelope: dict[str, Any], *, now: int = T+550) -> dict[str, Any]:
        return apply(self.path, self.spool, self.policy, self.pin, envelope,
                     witness_key=self.key, as_of_ns=now)

    def test_exact_prefix_and_restart_recovery(self) -> None:
        auth = self.authorization()
        self.assertEqual(auth["payload"]["target_head"], self.heads[2])
        self.assertEqual(verify(self.mirror, self.policy, self.pin, GENESIS, T+500)["segments"], 0)
        result = self.commit(auth)
        self.assertEqual(result["target_segments"], 2)
        self.assertEqual(verify(self.path, self.policy, self.pin, self.heads[2], T+550)["records"], 2)
        # Simulate process death after commit but before any receipt exists.
        self.assertEqual(list(self.receipts.iterdir()), [])
        for i in (1, 2):
            (self.spool/f"segment-{i:08d}.json").unlink()
        recovered = self.commit(auth, now=T+900)
        self.assertEqual(result, recovered)
        receipt = publish_receipt(self.receipts, recovered)
        self.assertEqual(publish_receipt(self.receipts, result), receipt)
        self.assertEqual(receipt.read_text(), canonical_json(result))
        self.assertFalse(result["authorizes_orders"])

    def test_missing_segment_is_atomic(self) -> None:
        auth = self.authorization()
        (self.spool/"segment-00000002.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.commit(auth)
        self.assertEqual(verify(self.path, self.policy, self.pin, GENESIS, T+550)["records"], 0)

    def test_wrong_signed_target_rolls_back(self) -> None:
        auth = self.authorization()
        auth["payload"]["target_head"] = self.heads[3]
        auth["signature"] = self.witness.sign(signing_bytes(auth["payload"])).hex()
        with self.assertRaisesRegex(ValueError, "target mismatch"):
            self.commit(auth)
        self.assertEqual(verify(self.path, self.policy, self.pin, GENESIS, T+550)["records"], 0)

    def test_invalid_signature_distinct_keys_and_expiry(self) -> None:
        auth = self.authorization()
        bad = deepcopy(auth)
        bad["signature"] = "0"*128
        with self.assertRaisesRegex(ValueError, "signature"):
            self.commit(bad)
        with self.assertRaisesRegex(ValueError, "distinct"):
            apply(self.path, self.spool, self.policy, self.pin, auth,
                  witness_key=self.policy["producer_key"], as_of_ns=T+550)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.commit(auth, now=T+601)
        self.assertEqual(verify(self.path, self.policy, self.pin, GENESIS, T+601)["records"], 0)

    def test_next_authorization_and_stale_previous(self) -> None:
        first = self.authorization()
        self.commit(first)
        apply(self.mirror, self.spool, self.policy, self.pin, first,
              witness_key=self.key, as_of_ns=T+550)
        second = self.authorization(2, self.heads[2], issued=T+600)
        result = self.commit(second, now=T+650)
        self.assertEqual(result["target_head"], self.heads[4])
        with self.assertRaisesRegex(ValueError, "sequence conflict"):
            self.commit(first, now=T+650)

    def test_receipt_conflict_stops_publication(self) -> None:
        result = self.commit(self.authorization())
        path = self.receipts/f"{result['authorization_sha256']}.json"
        path.write_text("conflict")
        path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "receipt conflict"):
            publish_receipt(self.receipts, result)
        self.assertEqual(path.read_text(), "conflict")

    def test_preview_cli_is_read_only_and_exact(self) -> None:
        manifest = {"schema": "scorpion.capture-checkpoint-preview-input.v1",
                    "authority": "RESEARCH_ONLY", "spool": str(self.spool), "segments": 2,
                    "expires_ns": T+600,
                    "capture": {"journal": str(self.mirror), "policy": self.policy,
                                "policy_pin": self.pin, "external_head": GENESIS}}
        result = execute(manifest, T+500)
        self.assertEqual(result["authorization_payload"], self.authorization()["payload"])
        self.assertFalse(result["witness_signature_present"])
        self.assertEqual(verify(self.mirror, self.policy, self.pin, GENESIS, T+500)["segments"], 0)

    def test_future_review_cannot_enter_earlier_authorization(self) -> None:
        with self.assertRaises(ValueError):
            self.authorization(4, issued=T+250)
        self.assertEqual(verify(self.mirror, self.policy, self.pin, GENESIS, T+500)["segments"], 0)

    def test_symlink_receipt_refused(self) -> None:
        result = self.commit(self.authorization())
        path = self.receipts/f"{result['authorization_sha256']}.json"
        victim = self.receipts/"victim"
        victim.write_text(canonical_json(result))
        victim.chmod(0o600)
        path.symlink_to(victim)
        with self.assertRaises(OSError):
            publish_receipt(self.receipts, result)


    def continuity_plan(self) -> tuple[dict[str, Any], dict[str, CaptureSource]]:
        self.commit(self.authorization(4))
        source = CaptureSource(self.path, self.policy, self.pin, self.heads[4])
        plan = {"schema": "scorpion.capture-continuity-plan.v1",
                "authority": "RESEARCH_ONLY", "frozen_ns": T, "data_class": "SYNTHETIC",
                "windows": [{"identity": "1"*32, "policy_sha256": self.pin,
                             "start_ns": T+50, "end_ns": T+450, "deadline_ns": T+500,
                             "requirements": {"QUOTE": {"minimum_distinct_times": 4,
                                 "maximum_silence_ns": 100, "maximum_availability_delay_ns": 2}}}]}
        return plan, {self.pin: source}

    def test_continuity_explicit_window_passes_and_empty_window_fails(self) -> None:
        plan, sources = self.continuity_plan()
        output = assess(sources, plan, as_of_ns=T+550)
        self.assertEqual(output["passing_windows"], 1)
        self.assertFalse(output["vendor_uptime_verified"])
        empty = deepcopy(plan["windows"][0])
        empty.update(identity="2"*32, start_ns=T+450, end_ns=T+550, deadline_ns=T+550)
        plan["windows"].append(empty)
        output = assess(sources, plan, as_of_ns=T+550)
        self.assertEqual(output["passing_windows"], 1)
        self.assertEqual(output["planned_windows"], 2)
        self.assertEqual(output["rows"][1]["checks"][0]["timely_distinct_timestamps"], 0)
        self.assertEqual(output["status"], "REVIEW_REQUIRED")

    def test_continuity_late_review_does_not_retroactively_pass(self) -> None:
        plan, sources = self.continuity_plan()
        plan["windows"][0].update(end_ns=T+401, deadline_ns=T+401)
        output = assess(sources, plan, as_of_ns=T+550)
        row = output["rows"][0]["checks"][0]
        self.assertEqual(row["observed_records"], 4)
        self.assertEqual(row["timely_distinct_timestamps"], 3)
        self.assertEqual(row["late_or_delayed_records"], 1)
        self.assertEqual(output["passing_windows"], 0)

    def test_continuity_scope_overlap_and_elapsed_deadline(self) -> None:
        plan, sources = self.continuity_plan()
        with self.assertRaises(ValueError):
            assess(sources, plan, as_of_ns=T+499)
        duplicate = deepcopy(plan["windows"][0])
        duplicate["identity"] = "2"*32
        plan["windows"].append(duplicate)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            assess(sources, plan, as_of_ns=T+550)

    def test_continuity_manifest_and_delay_threshold(self) -> None:
        plan, _ = self.continuity_plan()
        plan["windows"][0]["requirements"]["QUOTE"]["maximum_availability_delay_ns"] = 1
        manifest = {"schema": "scorpion.capture-continuity-input.v1",
                    "authority": "RESEARCH_ONLY", "plan": plan,
                    "captures": [{"journal": str(self.path), "policy": self.policy,
                                  "policy_pin": self.pin, "external_head": self.heads[4]}]}
        output = execute(manifest, T+550)
        self.assertEqual(output["passing_windows"], 0)
        self.assertEqual(output["rows"][0]["checks"][0]["late_or_delayed_records"], 4)
        self.assertFalse(output["market_coverage_complete"])
