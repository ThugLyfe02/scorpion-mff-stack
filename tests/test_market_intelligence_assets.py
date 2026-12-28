import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.market_asset_license import redeem, signing_bytes
from scorpion.market_asset_memory import GENESIS, append, initialize, verify
from scorpion.market_intelligence_assets import (
    Quote,
    QuoteIndex,
    Study,
    analyze,
    mark,
    pinned,
    verify_report,
)
from scorpion.provenance import canonical_json, stable_hash

START = 1_800_000_000_000
AS_OF = START+200_000
NOW = datetime(2026, 12, 28, 18, tzinfo=UTC)


def token(n: int) -> str:
    return f"{n:032x}"


def fixture(offset: int = 0) -> tuple[dict, dict]:  # type: ignore[type-arg]
    studies, quotes = [], []
    for n in range(10):
        known = START+n*12_000
        for m, market in enumerate(("EQUITY", "FUTURE")):
            identity = offset+100+n*2+m
            instrument = token(identity+1000)
            studies.append({
                "identity": token(identity), "strategy": token(1), "caller": token(2),
                "instrument": instrument, "market": market, "regime": "TREND",
                "regime_ms": known-1, "known_ms": known, "exit_ms": known+8000,
                "direction": 1, "quantity": 2, "multiplier": 1 if m == 0 else 50,
                "fee_per_unit_micro": 0, "pair": token(10000+n+offset),
            })
            for delta, bid, ask in (
                (0, 990_000, 1_000_000), (1000, 1_000_000, 1_010_000),
                (5000, 1_020_000, 1_030_000), (8000, 1_040_000 if n < 5 else 1_010_000,
                                            1_050_000 if n < 5 else 1_020_000),
            ):
                quotes.append({"instrument": instrument, "event_ms": known+delta,
                               "receipt_ms": known+delta, "bid_micro": bid, "ask_micro": ask,
                               "bid_size": 8, "ask_size": 8})
    plan = {"schema": "scorpion.market-study-plan.v1", "authority": "RESEARCH_ONLY",
            "data_class": "SYNTHETIC", "registered_ms": START-1, "split_ms": START+60_000,
            "max_quote_age_ms": 500, "studies": studies,
            "research_trials": [
                {"identity": token(20000+i+offset), "domain": "EQUITY",
                 "baseline_cost": 10, "candidate_cost": 5,
                 "baseline_success": True, "candidate_success": i != 0} for i in range(5)
            ]}
    return plan, {"schema": "scorpion.market-quote-tape.v1", "authority": "RESEARCH_ONLY",
                  "quotes": quotes}


def report(plan=None, tape=None, **kwargs):  # type: ignore[no-untyped-def]
    if plan is None:
        plan, tape = fixture()
    return analyze(plan, tape, plan_pin=stable_hash(plan), tape_pin=stable_hash(tape),
                   as_of=kwargs.get("as_of", AS_OF))


class TestMarketIntelligence(TestCase):
    def test_all_seven_assets_and_no_authority(self) -> None:
        r = report()
        verify_report(r)
        self.assertEqual(r["study_count"], 20)
        self.assertEqual(len(r["memory"]), 20)
        self.assertNotIn("instrument", r["memory"][0])
        self.assertEqual(r["decay"][0]["delta_bps"], {"numerator": -300, "denominator": 1})
        self.assertEqual(r["counterfactual"][0]["delta_bps"], {"numerator": 0, "denominator": 1})
        self.assertLess(r["counterfactual"][1]["delta_bps"]["numerator"], 0)
        self.assertEqual(r["caller_fingerprints"][0]["baseline"]["positive_count"], 10)
        self.assertEqual([x["known"] for x in r["capacity"]], [20, 20, 0])
        self.assertEqual(r["transfer"][0]["delta_bps"], {"numerator": 0, "denominator": 1})
        self.assertEqual(r["research_economics"][0]["regressions"], 1)
        self.assertEqual(r["research_economics"][0]["cost_saved"], 25)
        for key in ("authorizes_orders", "authorizes_promotion", "certifies_capacity",
                    "certifies_performance", "source_authenticity_verified"):
            self.assertIs(r[key], False)

    def test_missing_preserves_roster_and_suppresses_means(self) -> None:
        plan, tape = fixture()
        tape["quotes"] = tape["quotes"][1:]
        r = report(plan, tape)
        self.assertEqual(r["study_count"], 20)
        self.assertEqual(r["memory"][0]["baseline"]["status"], "MISSING_OR_CONFLICTING_QUOTE")
        self.assertIsNone(r["decay"][0]["delta_bps"])
        self.assertIsNone(r["counterfactual"][1]["delta_bps"])
        self.assertIsNone(r["transfer"][0]["delta_bps"])
        self.assertEqual(r["capacity"][0]["unknown"], 1)

    def test_receipt_cutoff_tie_and_late_old_quote(self) -> None:
        i = token(5)
        q = Quote(i, START, START+10, 100, 101, 5, 5)
        later = Quote(i, START+30, START+40, 102, 103, 5, 5)
        conflicting = Quote(i, START+30, START+50, 104, 105, 5, 5)
        old = Quote(i, START+1, START+60, 98, 99, 5, 5)
        newer = Quote(i, START+70, START+70, 110, 111, 5, 5)
        index = QuoteIndex((later, conflicting, old, q, newer), as_of=START+100)
        self.assertIsNone(index.at(i, START+9, 1000))
        self.assertEqual(index.at(i, START+40, 1000), later)
        self.assertIsNone(index.at(i, START+60, 1000))
        self.assertEqual(index.at(i, START+70, 1000), newer)
        self.assertIsNone(index.at(i, START+100, 20))

    def test_short_marks_and_conservative_fee(self) -> None:
        s = Study(token(1), token(2), token(3), token(4), "FUTURE", "RANGE", START,
                  START, START+1000, -1, 2, 10, 100, None)
        idx = QuoteIndex((Quote(token(4), START, START, 1000, 1100, 10, 10),
                          Quote(token(4), START+1000, START+1000, 900, 950, 10, 10)),
                         as_of=AS_OF)
        m = mark(s, idx, as_of=AS_OF, max_age=500, delay=0, clip=1, haircut_bps=5000)
        self.assertEqual(m.mark_micro, 800)
        self.assertEqual(m.mark_bps, 400)
        self.assertEqual(mark(s, idx, as_of=AS_OF, max_age=500, delay=0, clip=4,
                              haircut_bps=5000).status, "DISPLAYED_DEPTH_INSUFFICIENT")
        self.assertEqual(mark(s, idx, as_of=AS_OF, max_age=500, delay=1000, clip=1,
                              haircut_bps=5000).status, "INAPPLICABLE_DELAY")

    def test_pending_exit_not_reconstructed_from_future(self) -> None:
        plan, tape = fixture()
        cutoff = START+1000
        tape["quotes"] = [q for q in tape["quotes"] if q["receipt_ms"] <= cutoff]
        r = report(plan, tape, as_of=cutoff)
        self.assertTrue(all(row["baseline"]["status"] == "PENDING_EXIT" for row in r["memory"]))
        self.assertEqual(r["capacity"][0]["unknown"], 20)

    def test_reject_future_receipts_bad_regime_duplicates_and_pair_mismatch(self) -> None:
        for mode in ("future", "regime", "duplicate", "pair", "prospective", "instrument"):
            plan, tape = fixture()
            if mode == "future":
                tape["quotes"][0]["receipt_ms"] = AS_OF+1
            elif mode == "regime":
                plan["studies"][0]["regime_ms"] = START+1
            elif mode == "duplicate":
                plan["studies"].append(plan["studies"][0])
            elif mode == "pair":
                plan["studies"][0]["pair"] = token(99999)
            elif mode == "prospective":
                plan["data_class"] = "DECLARED_PROSPECTIVE"
                plan["registered_ms"] = START+1
            else:
                plan["studies"][1]["instrument"] = plan["studies"][0]["instrument"]
            with self.assertRaises(ValueError):
                report(plan, tape)

    def test_mark_and_report_determinism(self) -> None:
        one, two = report(), report()
        self.assertEqual(one, two)
        one["memory"][0]["baseline"]["mark_bps"] = 9999
        with self.assertRaises(ValueError):
            verify_report(one)

    def test_private_pinned_source_bytes(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp)/"plan"
            raw = canonical_json(fixture()[0]).encode()
            p.write_bytes(raw)
            p.chmod(0o600)
            self.assertEqual(pinned(p, hashlib.sha256(raw).hexdigest(), 1 << 20), json.loads(raw))
            with self.assertRaises(ValueError):
                pinned(p, "0"*64, 1 << 20)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                pinned(p, hashlib.sha256(raw).hexdigest(), 1 << 20)


class TestMarketMemory(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"memory.db"
        initialize(self.path)

    def test_append_verify_and_stale_or_reused_rejection(self) -> None:
        first = report()
        head = append(self.path, first, GENESIS)
        self.assertEqual(verify(self.path, head)["archived_studies"], 20)
        with self.assertRaises(ValueError):
            append(self.path, first, head)
        with self.assertRaises(ValueError):
            verify(self.path, GENESIS)
        p, t = fixture(offset=100)
        next_head = append(self.path, report(p, t), head)
        self.assertEqual(verify(self.path, next_head)["archived_studies"], 40)
        self.assertEqual(verify(self.path, next_head)["reports"], 2)
        self.assertEqual(verify(self.path, next_head)["archived_trials"], 10)
        p, t = fixture(offset=200)
        p["research_trials"] = fixture()[0]["research_trials"]
        with self.assertRaises(ValueError):
            append(self.path, report(p, t), next_head)
        with self.assertRaises(ValueError):
            append(self.path, report(p, t), head)

    def test_transactional_claim_concurrency(self) -> None:
        candidate = report()
        def run(_: int) -> bool:
            try:
                append(self.path, candidate, GENESIS)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(run, (1, 2))), 1)

    def test_detect_index_tampering(self) -> None:
        head = append(self.path, report(), GENESIS)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM asset_studies")
        with self.assertRaises(ValueError):
            verify(self.path, head)

    def test_pending_not_archived_and_no_reinitialization(self) -> None:
        plan, tape = fixture()
        tape["quotes"] = []
        pending = report(plan, tape, as_of=START+1000)
        with self.assertRaises(ValueError):
            append(self.path, pending, GENESIS)
        with self.assertRaises(FileExistsError):
            initialize(self.path)

    def test_missing_elapsed_is_archived_not_silently_dropped(self) -> None:
        plan, tape = fixture()
        tape["quotes"] = []
        head = append(self.path, report(plan, tape), GENESIS)
        self.assertEqual(verify(self.path, head)["archived_studies"], 20)


class TestAnalyticsLicense(TestCase):
    def setUp(self) -> None:
        self.report = report()
        self.key = Ed25519PrivateKey.generate()
        self.audience = token(100)
        self.payload = {"schema": "scorpion.market-analytics-license.v1",
                        "authority": "AGGREGATE_REVIEW_ONLY", "audience": self.audience,
                        "report_sha256": self.report["report_sha256"],
                        "products": ["CAPACITY_COVERAGE", "TRANSFER_COVERAGE"],
                        "issued_at": "2026-12-28T17:00:00Z", "expires_at": "2026-12-29T17:00:00Z"}
        self.envelope = {"payload": self.payload,
                         "signature": self.key.sign(signing_bytes(self.payload)).hex()}

    def redeem(self, **kwargs):  # type: ignore[no-untyped-def]
        values = {"public_key": self.key.public_key().public_bytes_raw(),
                  "audience": self.audience, "product": "CAPACITY_COVERAGE", "as_of": NOW}
        return redeem(self.report, self.envelope, **(values | kwargs))

    def test_licensed_aggregate_contains_no_proprietary_fields(self) -> None:
        result = self.redeem()
        text = canonical_json(result)
        for prohibited in ("caller", "strategy", token(2), "mark_bps", "instrument",
                           self.report["report_sha256"], "as_of_ms"):
            self.assertNotIn(prohibited, text)
        self.assertFalse(result["authorizes_data_redistribution"])
        self.assertFalse(result["certifies_performance"])

    def test_cross_audience_expiry_wrong_key_and_product(self) -> None:
        for kwargs in (
            {"audience": token(101)}, {"product": "COUNTERFACTUAL_COVERAGE"},
            {"as_of": NOW+timedelta(days=2)},
            {"public_key": Ed25519PrivateKey.generate().public_key().public_bytes_raw()},
        ):
            with self.assertRaises(ValueError):
                self.redeem(**kwargs)

    def test_signed_scope_cannot_be_expanded(self) -> None:
        self.payload["products"] = ["CAPACITY_COVERAGE", "COUNTERFACTUAL_COVERAGE",
                                    "TRANSFER_COVERAGE"]
        with self.assertRaises(ValueError):
            self.redeem(product="COUNTERFACTUAL_COVERAGE")

    def test_tampered_report_and_changed_report_digest(self) -> None:
        original = deepcopy(self.report)
        self.report["capacity"][0]["known"] = 999
        with self.assertRaises(ValueError):
            self.redeem()
        self.report = original
        self.report["capacity"][0]["known"] = 0
        self.report["report_sha256"] = stable_hash(
            {k: v for k, v in self.report.items() if k != "report_sha256"},
        )
        with self.assertRaises(ValueError):
            self.redeem()

    def test_small_group_suppression(self) -> None:
        p, t = fixture()
        p["studies"] = p["studies"][:2]
        instruments = {x["instrument"] for x in p["studies"]}
        t["quotes"] = [q for q in t["quotes"] if q["instrument"] in instruments]
        self.report = report(p, t)
        self.payload["report_sha256"] = self.report["report_sha256"]
        self.envelope["signature"] = self.key.sign(signing_bytes(self.payload)).hex()
        result = self.redeem()
        self.assertTrue(all(row["coverage"] is None for row in result["coverage"]))

    def test_market_vault_projection_preserves_declared_class_and_coverage(self) -> None:
        from scorpion.institutional_evidence_vault import project

        claim = project("MARKET_STUDY_SYNTHETIC", self.report)
        self.assertEqual(claim["known"], 20)
        self.assertEqual(claim["stage"], "QUOTE_MARK_COVERAGE_ONLY")
        self.assertNotIn("passed", claim)
        with self.assertRaises(ValueError):
            project("MARKET_STUDY_DECLARED_PROSPECTIVE", self.report)
        p, t = fixture()
        t["quotes"] = []
        incomplete = project("MARKET_STUDY_SYNTHETIC", report(p, t))
        self.assertEqual(incomplete["status"], "MARKS_INCOMPLETE")
        self.assertEqual(incomplete["known"], 0)
