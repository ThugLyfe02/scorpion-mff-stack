import hashlib
import json
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from scorpion.paper_campaign_progress import campaign_progress

REVISION = "a" * 40
ACCOUNT = "paper-test-account"


class CampaignProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plan = {
            "schema": "scorpion.paper-endurance-plan.v1", "authority": "REVIEW_ONLY",
            "revision": REVISION, "account_id": ACCOUNT,
            "registered_at": "2026-11-01T12:00:00+00:00",
            "first_session": "2026-11-02", "last_session": "2026-12-02",
        }
        self.plan_pin = self.write("plan.json", self.plan)
        self.index = {"schema": "scorpion.paper-endurance-index.v1",
                      "manifest_sha256": self.plan_pin, "sessions": {}}
        self.now = datetime(2026, 11, 3, 22, tzinfo=UTC)

    def write(self, name, value):
        raw = json.dumps(value, sort_keys=True).encode()
        (self.root / name).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def review(self):
        pin = self.write("index.json", self.index)
        return campaign_progress(
            manifest=self.root / "plan.json", manifest_pin=self.plan_pin,
            index=self.root / "index.json", index_pin=pin, evidence_dir=self.root,
            as_of=self.now,
        )

    def receipt(self, **changes):
        record = {
            "schema": "scorpion.paper-closeout-review.v1", "authority": "REVIEW_ONLY",
            "status": "RECONCILED_ROUND_TRIP", "revision": REVISION,
            "account_id": ACCOUNT, "session_date": "2026-11-02",
            "captured_at": "2026-11-02T21:10:00+00:00",
            "reviewed_at": "2026-11-02T22:00:00+00:00",
            "capture_sha256": "b" * 64, "ledger_head": "c" * 64,
            "buy_quantity": 1, "sell_quantity": 1, "orders": 2, "fill_activities": 2,
            "blockers": [], "round_trip_observed": True,
            "certifies_profitability": False, "authorizes_orders": False,
            "authorizes_live_orders": False,
        }
        record.update(changes)
        self.index["sessions"]["2026-11-02"] = self.write("2026-11-02.json", record)

    def test_missing_session_stays_in_denominator(self):
        self.receipt()
        result = self.review()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["reconciled"], 1)
        self.assertEqual(result["round_trip_sessions"], 1)
        self.assertGreaterEqual(result["expected"], 20)
        self.assertFalse(result["authorizes_orders"])

    def test_empty_session_does_not_create_round_trip(self):
        self.receipt(status="RECONCILED_NO_ROUND_TRIP", buy_quantity=0, sell_quantity=0,
                     orders=0, fill_activities=0, round_trip_observed=False)
        result = self.review()
        self.assertEqual(result["round_trip_sessions"], 0)
        self.assertEqual(result["reconciled"], 1)

    def test_inconsistent_round_trip_rejected(self):
        self.receipt(buy_quantity=0)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            self.review()

    def test_wrong_revision_rejected(self):
        self.receipt(revision="f" * 40)
        with self.assertRaisesRegex(ValueError, "scope"):
            self.review()

    def test_future_receipt_rejected(self):
        self.receipt(reviewed_at="2026-11-04T22:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "chronology"):
            self.review()

    def test_duplicate_receipt_rejected(self):
        self.receipt()
        self.index["sessions"]["2026-11-03"] = self.index["sessions"]["2026-11-02"]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.review()

    def test_plan_must_precede_first_session(self):
        self.plan["registered_at"] = "2026-11-02T22:00:00+00:00"
        self.plan_pin = self.write("plan.json", self.plan)
        self.index["manifest_sha256"] = self.plan_pin
        with self.assertRaisesRegex(ValueError, "prospective"):
            self.review()


if __name__ == "__main__":
    unittest.main()
