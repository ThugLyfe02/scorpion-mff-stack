from __future__ import annotations

import json
import unittest
from dataclasses import replace

from test_apex_wave5 import key, sign
from test_apex_wave6 import native_admit, native_fixture, rebind_segments

from scorpion.apex_capture_atlas import atlas
from scorpion.apex_native import NS
from scorpion.apex_overlap_audit import OverlapPolicy, analyze
from scorpion.apex_path_integrity import review
from scorpion.apex_robustness import FragilityPolicy, Stratum, evaluate
from scorpion.apex_runner_native import RunnerPolicy, Session, run_paths
from scorpion.apex_transfer import Rational
from scorpion.apex_wave11_cli import execute
from scorpion.provenance import canonical_json, stable_hash

POLICIES = (RunnerPolicy("base", 10, 0, 1, 100, 0), RunnerPolicy("split", 10, 5, 1, 100, 2))


def fixture(concurrent=False):
    plan, _, _, segments, records, native = native_fixture()
    signal = plan.signals[0]
    shift = 0 if concurrent else 1000
    plan = replace(plan, signals=(signal, replace(signal, identity="second",
                                                 event_ms=signal.event_ms+shift,
                                                 received_ms=signal.received_ms+shift)))
    if shift:
        extra_segments, extra_rows = [], []
        for s in segments:
            label = s.identity+"-second"
            rows = tuple(replace(r, segment=label, event_ns=r.event_ns+shift*NS,
                                 recv_ns=r.recv_ns+shift*NS) for r in records
                         if r.segment == s.identity)
            extra_segments.append(replace(s, identity=label, start_ns=s.start_ns+shift*NS,
                                          end_ns=s.end_ns+shift*NS,
                                          normalized_records_sha256=stable_hash(rows)))
            extra_rows.extend(rows)
        segments += tuple(extra_segments)
        records += tuple(extra_rows)
    reviewer = key("MARKET_DATA_REVIEWER", "md")
    capture = sign(reviewer, "apex-native-capture-review", 2000,
                   stable_hash((plan.contracts, segments, stable_hash(records))))
    from scorpion.apex_native import admit_native

    admitted = admit_native(plan.contracts, segments, records, capture, reviewer[1])
    report = run_paths(plan, admitted, native, POLICIES, "MICRO")
    return plan, segments, records, native, reviewer, capture, admitted, report


def rehash(report, rows):
    material = (report.plan_sha256, report.admission_sha256, report.policy_sha256, rows)
    return replace(report, paths=rows,
                   report_sha256=stable_hash(("apex-native-runners-v1", material)))


class IntegrityTests(unittest.TestCase):
    def test_independent_arithmetic_rejects_rehashed_cash(self):
        plan, _, _, native, _, _, admitted, report = fixture()
        verified = review(plan, admitted, native, POLICIES, "MICRO", report)
        self.assertEqual(verified.verified, len(report.paths))
        first = report.paths[0]
        marks = (*first.marks[:-1], replace(first.marks[-1], realized_cents=999999))
        forged = rehash(report, (replace(first, marks=marks), *report.paths[1:]))
        result = review(plan, admitted, native, POLICIES, "MICRO", forged)
        self.assertEqual(result.invalid, 1)
        self.assertIn("TRANSITION_OR_CASH_MISMATCH", result.cells[0].blockers)
        self.assertFalse(result.authorizes_orders)

    def test_missing_mark_is_detected(self):
        plan, _, _, native, _, _, admitted, report = fixture()
        row = report.paths[0]
        forged = rehash(report, (replace(row, marks=(row.marks[0], *row.marks[2:])),
                                 *report.paths[1:]))
        result = review(plan, admitted, native, POLICIES, "MICRO", forged)
        self.assertEqual(result.invalid, 1)
        self.assertIn("MARK_QUOTE_CLOCK_MISMATCH", result.cells[0].blockers)
        with self.assertRaises(ValueError):
            review(plan, admitted, native, POLICIES, "MICRO", rehash(report, report.paths[1:]))


class AtlasTests(unittest.TestCase):
    def test_depth_and_capture_window(self):
        plan, _, _, segments, records, native = native_fixture()
        admitted = native_admit(plan, segments, records)
        result = atlas(plan, admitted, native, "MICRO", 10)
        self.assertTrue(all(c.observed_quotes for c in result.cells))
        self.assertTrue(all(c.first_entry_wait_ns is not None for c in result.cells))
        thin = tuple(replace(r, bid_size=1) for r in records)
        admitted = native_admit(plan, rebind_segments(segments, thin), thin)
        self.assertTrue(all("WINDOW_DEPTH_SHORTFALL" in c.blockers
                            for c in atlas(plan, admitted, native, "MICRO", 10).cells))
        self.assertFalse(result.establishes_vendor_completeness)


class FragilityTests(unittest.TestCase):
    def test_exact_cost_tolerance_and_independent_groups(self):
        plan, _, _, native, _, _, admitted, report = fixture()
        checked = review(plan, admitted, native, POLICIES, "MICRO", report)
        family = FragilityPolicy((Session("first", 80*NS, 220*NS, ("call-1",)),
                                  Session("second", 1080*NS, 1220*NS, ("second",))),
                                 (Stratum("first", "a"), Stratum("second", "b")),
                                 "split", ("base",), 10000, 1000, 10000)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        pin = stable_hash((stable_hash(plan), report.policy_sha256, family))
        seal = sign(cu, "apex-fragility-seal", 10, pin)
        proof = sign(rs, "apex-fragility-review", 2200,
                     stable_hash((pin, report.report_sha256, checked.report_sha256)))
        result = evaluate(plan, report, checked, family, seal, cu[1], proof, rs[1])
        cell = result.cells[0]
        self.assertEqual(cell.lower_cents, Rational(500, 1))
        self.assertEqual(cell.extra_cost_tolerance_cents_per_contract, 49)
        self.assertEqual(cell.worst_leave_stratum_lower_cents, Rational(500, 1))
        self.assertFalse(cell.blockers)
        with self.assertRaises(ValueError):
            evaluate(plan, report, checked, replace(family, clip_cents=20000),
                     seal, cu[1], proof, rs[1])


class OverlapTests(unittest.TestCase):
    def test_concurrent_exposure_not_netted(self):
        plan, _, _, native, _, _, admitted, report = fixture(concurrent=True)
        checked = review(plan, admitted, native, POLICIES, "MICRO", report)
        policy = OverlapPolicy("base", 0, 0, 10, 10, 100*NS)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        pin = stable_hash((stable_hash(plan), report.policy_sha256, policy))
        seal = sign(cu, "apex-overlap-seal", 10, pin)
        proof = sign(rs, "apex-overlap-review", 2200,
                     stable_hash((pin, report.report_sha256, checked.report_sha256)))
        result = analyze(plan, report, checked, policy, seal, cu[1], proof, rs[1])
        self.assertEqual(result.peak_observed_micro, 20)
        self.assertIn("GROSS_CAP_OBSERVED", result.blockers)
        self.assertEqual(result.samples[-1].marked_equity_cents, 4000)
        self.assertFalse(result.establishes_continuous_drawdown)


class CliTests(unittest.TestCase):
    def test_reconstructs_capture_and_modeled_paths(self):
        plan, segments, records, native, reviewer, capture, admitted, report = fixture()
        payload = dict(plan=plan, segments=segments, records=records, capture_claim=capture,
                       native_policy=native, size="MICRO", policies=POLICIES)
        actual = execute("integrity", json.loads(canonical_json(payload)),
                         {reviewer[1].key_id: reviewer[1]})
        self.assertEqual(actual, review(plan, admitted, native, POLICIES, "MICRO", report))


class RepairTests(unittest.TestCase):
    def test_missing_capture_dedup_and_thin_book_not_repurchase(self):
        from scorpion.apex_native import admit_native
        from scorpion.apex_repair_frontier import RepairPolicy, propose

        plan, segments, records, native, reviewer, _, _, _ = fixture(concurrent=True)
        # Only retain the other dated contract, making both target windows unknown.
        other = tuple(s for s in segments if s.symbol.startswith("NQ"))
        rows = tuple(r for r in records if r.segment in {s.identity for s in other})
        claim = sign(reviewer, "apex-native-capture-review", 2000,
                     stable_hash((plan.contracts, other, stable_hash(rows))))
        admission = admit_native(plan.contracts, other, rows, claim, reviewer[1])
        coverage = atlas(plan, admission, native, "MICRO", 10)
        result = propose(plan, native, coverage, RepairPolicy(1000*NS, 4))
        self.assertEqual(len(result.windows), 1)
        self.assertEqual(result.distinct_signals, 2)
        self.assertEqual(result.unmerged_symbol_ns, 2*result.proposed_symbol_ns)
        self.assertFalse(result.authorizes_download)
        thin = tuple(replace(r, bid_size=1) for r in records)
        rebound = rebind_segments(segments, thin)
        claim = sign(reviewer, "apex-native-capture-review", 2000,
                     stable_hash((plan.contracts, rebound, stable_hash(thin))))
        admission = admit_native(plan.contracts, rebound, thin, claim, reviewer[1])
        result = propose(plan, native, atlas(plan, admission, native, "MICRO", 10),
                         RepairPolicy(1000*NS, 4))
        self.assertFalse(result.windows)
        self.assertEqual(len(result.deferred), 2)


class MissingnessTests(unittest.TestCase):
    def test_unknown_pair_cannot_preserve_positive_bound(self):
        plan, _, _, native, _, _, admitted, report = fixture()
        target = report.paths[0]
        rows = tuple(replace(r, state="ENDPOINT_UNKNOWN", marks=(), net_cents=None)
                     if r is target else r for r in report.paths)
        report = rehash(report, rows)
        checked = review(plan, admitted, native, POLICIES, "MICRO", report)
        self.assertEqual(checked.unknown, 1)
        self.assertEqual(checked.invalid, 0)
        family = FragilityPolicy((Session("first", 80*NS, 220*NS, ("call-1",)),
                                  Session("second", 1080*NS, 1220*NS, ("second",))),
                                 (Stratum("first", "a"), Stratum("second", "b")),
                                 "split", ("base",), 1000, 1000, 10000)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        pin = stable_hash((stable_hash(plan), report.policy_sha256, family))
        seal = sign(cu, "apex-fragility-seal", 10, pin)
        proof = sign(rs, "apex-fragility-review", 2200,
                     stable_hash((pin, report.report_sha256, checked.report_sha256)))
        result = evaluate(plan, report, checked, family, seal, cu[1], proof, rs[1])
        cell = result.cells[0]
        self.assertEqual(cell.matched, 1)
        self.assertEqual(cell.lower_cents, Rational(-250, 1))
        self.assertEqual(cell.upper_cents, Rational(750, 1))
        self.assertEqual(cell.missing_average_needed_cents, Rational(-500, 1))
        self.assertIsNone(cell.extra_cost_tolerance_cents_per_contract)
        self.assertIn("STRATUM_COVERAGE_SHORTFALL", cell.blockers)


class ArchiveTests(unittest.TestCase):
    def test_private_pin_and_no_extraction(self):
        import hashlib
        import tempfile
        import zipfile
        from pathlib import Path

        from test_apex_wave5 import source

        from scorpion.apex_archive_intake import inventory

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"archive.zip"
            csv = source().content
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("private/calls.csv", csv)
                z.writestr("private/ignored.py", "raise RuntimeError('never execute')")
            path.chmod(0o600)
            pin = hashlib.sha256(path.read_bytes()).hexdigest()
            result = inventory(path, pin, "private/calls.csv")
            self.assertGreater(result.total_rows, 0)
            self.assertEqual(result.receipt_verified_signals, 0)
            self.assertEqual(list(Path(d).iterdir()), [path])
            with self.assertRaises(ValueError):
                inventory(path, "0"*64, "private/calls.csv")
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("../escape.csv", csv)
            pin = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                inventory(path, pin, "private/calls.csv")

    def test_combined_explicit_members_reject_duplicate_source(self):
        import hashlib
        import tempfile
        import zipfile
        from pathlib import Path

        from test_apex_wave5 import source

        from scorpion.apex_archive_intake import inventory_members

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"archive.zip"
            content = source().content
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("a.csv", content)
                z.writestr("b.csv", content)
            path.chmod(0o600)
            pin = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                inventory_members(path, pin, ("a.csv", "b.csv"))
