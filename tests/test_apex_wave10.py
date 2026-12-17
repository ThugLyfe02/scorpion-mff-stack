from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave9
from test_apex_wave5 import HEX, key, sign
from test_apex_wave6 import surveillance_fixture
from test_apex_wave8 import guard_fixture
from test_apex_wave9 import roundtrip

from scorpion.apex_execution_markout import MarkoutPolicy, analyze
from scorpion.apex_intraday_paper import BookMark
from scorpion.apex_marginal_risk import attribute
from scorpion.apex_portfolio_guard import assess
from scorpion.apex_provider_reconcile import Position, Snapshot, Working, compare, read_snapshot
from scorpion.apex_regime_stress import RegimePolicy, Scenario, stress
from scorpion.apex_retirement import GENESIS, Review, decide
from scorpion.apex_runner_native import AccountPolicy
from scorpion.apex_surveillance import monitor
from scorpion.provenance import stable_hash


class ProviderTests(unittest.TestCase):
    def test_exact_reconciliation_and_hidden_order(self):
        with tempfile.TemporaryDirectory() as d:
            args, audit, _, _ = roundtrip(Path(d)/"journal")
        campaign, _, reviewer, observer = args
        snapshot = Snapshot(campaign.account, campaign.venue, "PAPER", stable_hash(campaign),
                            audit.report_sha256, HEX, 220, campaign.starts_ms, (), (),
                            audit.fills, True)
        ac = sign(reviewer, "apex-provider-audit-review", 215, audit.report_sha256)

        def check(s):
            claim = sign(observer, "apex-provider-snapshot", 225, stable_hash(s))
            return compare(campaign, audit, s, claim, observer[1], ac, reviewer[1], 230, 15)

        self.assertEqual(check(snapshot).status, "DECLARED_SNAPSHOT_RECONCILED")
        edited = replace(snapshot, working=(Working("extra", "MNQH2027", 1, 1),),
                         positions=(Position("MNQH2027", 1),))
        result = check(edited)
        self.assertEqual(result.mismatched_order_ids, ("extra",))
        self.assertEqual(result.mismatched_symbols, ("MNQH2027",))
        self.assertFalse(result.authorizes_orders)
        changed = replace(snapshot, fills=(replace(snapshot.fills[0], fee_cents=0),
                                          snapshot.fills[1]))
        self.assertIn("FILL_MISMATCH", check(changed).blockers)
        self.assertIn("INCOMPLETE_ACCOUNT_HISTORY",
                      check(replace(snapshot, complete=False)).blockers)

        class Source:
            def snapshot(self, account, campaign_sha256, audit_sha256):
                return snapshot

        self.assertEqual(read_snapshot(Source(), campaign, audit), snapshot)


class ExecutionTests(unittest.TestCase):
    def test_markout_adverse_and_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            args, audit, _, _ = roundtrip(Path(d)/"journal")
        campaign, _, _, observer = args
        reviewer = key("MARKET_DATA_REVIEWER", "md")
        fill = audit.fills[0]
        policy = MarkoutPolicy((10, 20), 5)
        books = tuple(BookMark(t, "MNQH2027", t-2, t-1, bid, bid+1, HEX)
                      for t, bid in ((139, 998), (149, 1001), (159, 995)))
        scope = stable_hash((campaign, policy))
        fc = sign(observer, "apex-markout-fills", 250, stable_hash((scope, (fill,))))

        def check(rows):
            qc = sign(reviewer, "apex-markout-books", 250, stable_hash((scope, rows)))
            return analyze(campaign, (fill,), rows, policy, fc, observer[1], qc, reviewer[1])

        result = check(books)
        self.assertEqual(result.total_adverse_execution_cents, 500)
        self.assertEqual(result.horizon_totals_cents, (0, -3000))
        self.assertEqual(check(books[:-1]).horizon_totals_cents, (0, None))
        self.assertFalse(result.establishes_market_impact)


class StressTests(unittest.TestCase):
    def test_scenario_breach_and_reversal(self):
        _, report, family = test_apex_wave9.InferenceTests.fixture()
        ids = tuple(s.identity for s in family.sessions)
        policy = RegimePolicy(family.sessions, ("base", "split"), 0,
                              AccountPolicy("STATIC", 10000, 10000, 1000, 1, 10000),
                              (Scenario("base-order", ids, 0, 0),
                               Scenario("reverse-cost", tuple(reversed(ids)), 1, 2000)))
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        pin = stable_hash((report.plan_sha256, report.policy_sha256, policy))
        seal = sign(cu, "apex-regime-seal", 10, pin)
        proof = sign(rs, "apex-regime-review", 8000, stable_hash((pin, report.report_sha256)))
        result = stress(report, policy, seal, cu[1], proof, rs[1])
        self.assertEqual(len(result.cells), 4)
        self.assertTrue(all(e.modeled_breached == 1 for e in result.envelopes))
        self.assertFalse(result.establishes_survival_probability)
        with self.assertRaises(ValueError):
            stress(report, replace(policy, delay_ms=20), seal, cu[1], proof, rs[1])


class MarginalTests(unittest.TestCase):
    def test_no_cross_account_offset(self):
        args = guard_fixture()
        guard = assess(*args)
        limits, states, actual, proposed, _, shocks, policy = args[:7]
        r, s = key("ACCOUNT_REVIEWER", "r2"), key("RESEARCHER", "s2")
        pin = stable_hash((guard.report_sha256, limits, states, actual, proposed, shocks, policy))
        gc = sign(r, "apex-marginal-guard", 101, pin)
        rc = sign(s, "apex-marginal-reconstruction", 102, pin)
        report = attribute(guard, limits, states, actual, proposed, shocks, policy,
                           rc, s[1], gc, r[1])
        self.assertEqual([row.removal_reduces_worst_cents for row in report.rows], [50000, 50000])
        self.assertFalse(report.authorizes_orders)


class RetirementTests(unittest.TestCase):
    def test_cannot_defer_alert_or_reverse_retirement(self):
        m = monitor(*surveillance_fixture())
        o, r = key("PAPER_OBSERVER", "o"), key("ACCOUNT_REVIEWER", "r")
        proof = sign(o, "apex-retirement-monitor", 2000, stable_hash((HEX, m.report_sha256)))

        def check(decision, prior=None):
            review = Review(HEX, m.campaign_sha256, m.report_sha256,
                            prior.report_sha256 if prior else GENESIS, decision,
                            2010 if prior is None else 2020)
            claim = sign(r, "apex-retirement-review", review.decided_ms, stable_hash(review))
            return decide(review, m, prior, proof, o[1], claim, r[1])

        with self.assertRaises(ValueError):
            check("DEFER")
        retired = check("RETIRE")
        self.assertEqual(retired.disposition, "RETIRE")
        with self.assertRaises(ValueError):
            check("QUARANTINE", retired)


class LineageTests(unittest.TestCase):
    def test_declared_lineage_and_record_limit(self):
        from test_apex_wave6 import native_admit, native_fixture

        from scorpion.apex_acquisition import Acquisition, Request
        from scorpion.apex_download import DownloadReport, DownloadRow, PurchaseApproval
        from scorpion.apex_historical_lineage import Conversion, reconcile
        from scorpion.apex_native import NS

        plan, _, _, segments, records, _ = native_fixture()
        native = native_admit(plan, segments, records)
        requests = tuple(Request("req"+str(i), s.symbol, s.instrument_id, "mbp-1",
                                 s.start_ns//NS, s.end_ns//NS, ("call-1",))
                         for i, s in enumerate(segments))
        av = (stable_hash(plan), HEX, HEX, requests, (), 280, 280)
        acq = Acquisition(*av, stable_hash(("apex-acquisition-v1", av)))
        approval = PurchaseApproval("camp", acq.report_sha256, HEX, 800, 1000, 1000, 10000, True)
        cu, md = key("CUSTODIAN", "cu"), key("MARKET_DATA_REVIEWER", "md")
        conversions = tuple(Conversion(r.identity, s.identity, HEX, s.original_export_sha256, HEX)
                            for r, s in zip(requests, segments, strict=True))

        def check(limit):
            rows = tuple(DownloadRow(r.identity, "DOWNLOADED_UNREVIEWED", limit, HEX, 100)
                         for r in requests)
            dv = (stable_hash(approval), rows, "DOWNLOADS_UNREVIEWED")
            report = DownloadReport(*dv, stable_hash(("apex-download-v1", dv)))
            receipt = sign(cu, "apex-historical-receipt", 400,
                           stable_hash((acq.report_sha256, approval, report.report_sha256)))
            proof = sign(md, "apex-historical-conversion", 500,
                         stable_hash((report.report_sha256, native.report_sha256, conversions)))
            return reconcile(acq, approval, report, native, conversions, receipt, cu[1],
                             proof, md[1])

        self.assertEqual(check(100).status, "DECLARED_LINEAGE_READY_FOR_REVIEW")
        self.assertIn("NATIVE_SEGMENT_UNQUALIFIED_OR_LIMIT_REACHED", check(9).blockers)
        self.assertFalse(check(100).verifies_raw_bytes)


class GapTests(unittest.TestCase):
    def test_matched_net_and_blocked_paper(self):
        from test_apex_wave6 import native_fixture
        from test_apex_wave7 import runners

        from scorpion.apex_execution_gap import compare
        from scorpion.apex_paper_bridge import IntegratedPaper
        from scorpion.apex_paper_evidence import PaperQualification, TradeAudit

        with tempfile.TemporaryDirectory() as d:
            c, audit, *args = test_apex_wave9.marks_fixture(Path(d)/"journal")
        from scorpion.apex_intraday_paper import reconcile

        marks = reconcile(c, audit, *args)
        plan = native_fixture()[0]
        c = replace(c, intents=(replace(c.intents[0], signal=plan.signals[0].identity),))
        model = runners()
        paper = PaperQualification(HEX, c.seal_sha256, c.strategy_sha256, HEX,
                                   "DECLARED_PAPER_ROUND_TRIPS_RECONCILED",
                                   (TradeAudit("i", "ROUND_TRIP_RECONCILED", 10, 10,
                                               1000, 0, 1),), (), 1000, 10, 0, HEX)
        r, o = key("RESEARCHER", "r"), key("PAPER_OBSERVER", "o")
        scope = stable_hash((c, model.report_sha256, "base", 0, 0))
        mc = sign(r, "apex-execution-gap-model", 250, scope)

        def check(blocked):
            values = (stable_hash(c), audit.report_sha256, paper, marks,
                      "BLOCKED" if blocked else "PAPER_EVIDENCE_READY_FOR_INDEPENDENT_REVIEW",
                      ("X",) if blocked else ())
            integrated = IntegratedPaper(*values, stable_hash(("apex-paper-integrated-v1", values)))
            pc = sign(o, "apex-execution-gap-paper", 260,
                      stable_hash((scope, integrated.report_sha256)))
            return compare(c, integrated, plan, model, "base", 0, 0, mc, r[1], pc, o[1])

        self.assertEqual(check(False).total_gap_cents, -1000)
        self.assertIsNone(check(True).total_gap_cents)


class DiskTests(unittest.TestCase):
    def test_local_artifact_replay_and_tampering(self):
        import hashlib

        from test_apex_wave6 import native_admit, native_fixture

        from scorpion.apex_acquisition import Acquisition, Request
        from scorpion.apex_disk_admission import validate
        from scorpion.apex_download import DownloadReport, DownloadRow, PurchaseApproval
        from scorpion.apex_historical_lineage import Conversion, reconcile
        from scorpion.apex_native import NS
        from scorpion.apex_vendor import REQUIRED, normalize_csv

        plan = native_fixture()[0]
        request = Request("c"*64, "MNQH2027", 2, "mbp-1", 90, 120, ("call-1",))
        raw = b"synthetic dbn bytes; no claim of real DBN"
        converter = b"# synthetic conversion artifact; not executed"
        csv = (",".join(REQUIRED)+"\n1,1,2,5,100000000,101000000,128,0,"
               "250000000,500000000,10,11\n").encode()
        hashes = tuple(hashlib.sha256(x).hexdigest() for x in (raw, csv, converter))
        export = normalize_csv(csv, hashes[1], "segment", request.symbol, 1, 2, 90*NS,
                               120*NS, 1, HEX)
        admitted = native_admit(plan, (export.segment,), export.records)
        av = (stable_hash(plan), HEX, HEX, (request,), (), 30, 30)
        acq = Acquisition(*av, stable_hash(("apex-acquisition-v1", av)))
        approval = PurchaseApproval("c", acq.report_sha256, HEX, 800, 1000, 100,
                                    10000, True)
        row = DownloadRow(request.identity, "DOWNLOADED_UNREVIEWED", 10, hashes[0], len(raw))
        dv = (stable_hash(approval), (row,), "DOWNLOADS_UNREVIEWED")
        download = DownloadReport(*dv, stable_hash(("apex-download-v1", dv)))
        conversions = (Conversion(request.identity, export.segment.identity, *hashes),)
        cu, md = key("CUSTODIAN", "cu"), key("MARKET_DATA_REVIEWER", "md")
        rc = sign(cu, "apex-historical-receipt", 400,
                  stable_hash((acq.report_sha256, approval, download.report_sha256)))
        lc = sign(md, "apex-historical-conversion", 500,
                  stable_hash((download.report_sha256, admitted.report_sha256, conversions)))
        lineage = reconcile(acq, approval, download, admitted, conversions, rc, cu[1], lc, md[1])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root/acq.report_sha256
            folder.mkdir(mode=0o700)
            slot = folder/request.identity
            slot.mkdir(mode=0o700)
            for name, content in (("capture.dbn.zst", raw), ("normalized.csv", csv),
                                  ("converter.py", converter)):
                file = slot/name
                file.write_bytes(content)
                file.chmod(0o600)
            args = (root, lineage, approval, download, admitted, conversions, export.records)
            result = validate(*args)
            self.assertEqual(result.reconstructed_records, 1)
            self.assertFalse(result.verifies_dbn_conversion)
            (slot/"normalized.csv").write_bytes(csv+b"\n")
            with self.assertRaises(ValueError):
                validate(*args)
