from __future__ import annotations

import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.institutional_book import BookEvent
from scorpion.institutional_capture_spool import POLICY, SEGMENT, drain, initialize, signing_bytes
from scorpion.institutional_compounding_cli import execute
from scorpion.institutional_execution_stress import INPUT, stress
from scorpion.institutional_execution_twin import Scenario
from scorpion.institutional_twin_calibration import CaptureSource
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import canonical_json, stable_hash

T = 1_700_000_000_000_000_000


class TestExecutionStress(unittest.TestCase):
    case_start = 1

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        root.chmod(0o700)
        spool = root/"spool"
        spool.mkdir(mode=0o700)
        producer, reviewer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        policy = {"schema": POLICY, "authority": "NORMALIZED_RESEARCH_ONLY",
                  "data_class": "SYNTHETIC", "dataset": "TEST", "stream": "V", "instrument": "XYZ",
                  "producer_key": producer.public_key().public_bytes_raw().hex(),
                  "reviewer_key": reviewer.public_key().public_bytes_raw().hex(),
                  "entitlement_reference_sha256": "f"*64, "valid_from_ns": T,
                  "valid_until_ns": T+10000, "max_lag_ns": 100, "max_records": 64}
        pin = stable_hash(policy)
        path = root/"capture.db"
        initialize(path, policy, pin)
        head = GENESIS
        self.cases = []
        events = []
        for i in range(5):
            decision = T+100+i*1000
            self.cases.append(asdict(Scenario(f"{i+self.case_start:032x}", "V", "XYZ",
                                              decision, 10, 100,
                                              "BUY", 5, 101, 1000, 0)))
            for time, action, name, side, price, size in [
                (decision-40, "RESET", "", "", 0, 0),
                (decision-30, "ADD", "bid", "BID", 99, 10),
                (decision-20, "ADD", "ask", "ASK", 101, 5),
                (decision+30, "CANCEL", "ask", "ASK", 101, 4),
            ]:
                events.append(BookEvent("V", "XYZ", len(events)+1, time, time+1, action,
                                        name, side, price, size))
        for seq, event in enumerate(events, 1):
            records = [{"source_id": stable_hash(("event", seq)),
                        "kind": "BOOK", "data": asdict(event)}]
            segment = {"schema": SEGMENT, "policy_sha256": pin, "sequence": seq,
                       "parent": head, "created_ns": event.known_ns, "first_record": seq,
                       "records": records, "normalized_sha256": stable_hash(records)}
            review = {"segment_sha256": stable_hash(segment), "reviewed_ns": event.known_ns+1,
                      "decision": "ADMIT_NORMALIZED_RESEARCH", "policy_sha256": pin}
            envelope = {"segment": segment, "review": review,
                        "producer_signature": producer.sign(signing_bytes("producer", segment)).hex(),
                        "reviewer_signature": reviewer.sign(signing_bytes("reviewer", review)).hex()}
            file = spool/f"segment-{seq:08d}.json"
            file.write_text(canonical_json(envelope))
            file.chmod(0o600)
            head = stable_hash(("scorpion.capture-link.v1", head, envelope))
        report = drain(path, spool, policy, pin, GENESIS, T+10000, limit=64)
        self.assertEqual(report["head"], head)
        self.source = CaptureSource(path, policy, pin, head)
        self.plan = {"schema": "scorpion.execution-delay-stress-plan.v1",
                     "authority": "RESEARCH_ONLY", "declared_freeze_ns": T,
                     "baseline_delay_ns": 10, "delays_ns": [10, 50],
                     "mode": "AGGRESSIVE", "cases": self.cases}

    def test_matched_delay_degradation_on_signed_replay(self) -> None:
        manifest: dict[str, Any] = {"schema": INPUT, "authority": "RESEARCH_ONLY", "plan": self.plan,
                    "capture": {"journal": str(self.source.journal), "policy": self.source.policy,
                                "policy_pin": self.source.policy_pin,
                                "external_head": self.source.external_head}}
        report = execute(manifest, T+10000)
        self.assertEqual(report["status"], "COMPLETE_DECLARED_DIAGNOSTIC")
        grid = report["grid"]
        self.assertEqual(grid[0]["mean_low_change"], {"numerator": 0, "denominator": 1})
        self.assertEqual(grid[1]["mean_low_change"], {"numerator": -4, "denominator": 5})
        self.assertEqual(grid[1]["mean_high_change"], {"numerator": -4, "denominator": 5})
        self.assertFalse(report["actual_fills_verified"])
        self.assertFalse(report["causal_effect_verified"])
        self.assertFalse(report["authorizes_orders"])

    def test_grid_abstains_on_one_incomparable_case(self) -> None:
        self.cases[-1]["limit_nano"] = 99
        report = stress(self.source, self.plan, as_of_ns=T+10000)
        self.assertEqual(report["status"], "ABSTAIN_INCOMPLETE_GRID")
        self.assertEqual(report["grid"][0]["paired_cases"], 4)
        self.assertIsNone(report["grid"][0]["mean_low_change"])
        self.assertIsNone(report["grid"][1]["mean_low_change"])

    def test_overlap_and_unelapsed_horizons(self) -> None:
        with self.assertRaises(ValueError):
            stress(self.source, self.plan, as_of_ns=T+4200)
        self.cases[1]["decision_ns"] = T+120
        with self.assertRaisesRegex(ValueError, "overlapping"):
            stress(self.source, self.plan, as_of_ns=T+10000)

    def test_bad_checkpoint(self) -> None:
        source = CaptureSource(self.source.journal, self.source.policy, self.source.policy_pin,
                               GENESIS)
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            stress(source, self.plan, as_of_ns=T+10000)
