from __future__ import annotations

import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, acquisition_fixture, key, sign
from test_apex_wave6 import native_fixture, rebind_segments

from scorpion.apex_acquisition import Estimate, plan_acquisition
from scorpion.apex_download import PurchaseApproval, acquire
from scorpion.apex_native import NS, admit_native
from scorpion.apex_native_seal import (
    Config,
    NativeRelease,
    NativeSeal,
    commitment,
    configuration,
    release,
    train,
)
from scorpion.apex_portfolio_guard import (
    AccountLimit,
    AccountState,
    Exposure,
    GuardPolicy,
    Shock,
    assess,
)
from scorpion.apex_roster import Admission
from scorpion.apex_runner_native import AccountPolicy, RunnerPolicy, Session
from scorpion.provenance import stable_hash


def download_fixture():
    plan, bindings, policy = acquisition_fixture()
    policy = replace(policy, quote_max_age_ms=10000)
    acq = plan_acquisition(plan, bindings, policy)
    now = time.time_ns()//1_000_000
    estimates = tuple(Estimate(r.identity, now-100, 10, 100, 9, HEX) for r in acq.requests)
    approval = PurchaseApproval("c", acq.report_sha256, stable_hash(estimates),
                                now+10000, 1000, 1000, 10000, True)
    reviewer, custodian = key("MARKET_DATA_REVIEWER", "d"), key("CUSTODIAN", "c")
    quote = sign(reviewer, "apex-download-estimates", now-50,
                 stable_hash((acq.report_sha256, estimates)))
    claim = sign(custodian, "apex-download-approval", now-10, stable_hash(approval))
    return acq, policy, estimates, approval, quote, reviewer[1], claim, custodian[1]


class FakeVendor:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def get_range(self, **kwargs):
        self.calls.append(kwargs)
        kwargs["path"].write_bytes(b"fake dbn")
        if self.fail:
            raise RuntimeError("sensitive provider error")
        return None


class DownloadTests(unittest.TestCase):
    def test_signed_bounded_once(self):
        args = download_fixture()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fake = FakeVendor()
            report = acquire(*args, fake, root)
            self.assertEqual(report.status, "DOWNLOADS_UNREVIEWED")
            self.assertEqual(len(fake.calls), len(args[0].requests))
            self.assertEqual(fake.calls[0]["limit"], 10)
            self.assertFalse(report.verifies_final_charge)
            with self.assertRaises(FileExistsError):
                acquire(*args, fake, root)
            self.assertEqual(len(fake.calls), len(args[0].requests))

    def test_ambiguous_stops_and_redacts(self):
        args = download_fixture()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fake = FakeVendor(True)
            report = acquire(*args, fake, root)
            self.assertEqual(report.status, "STOPPED_RECONCILE")
            self.assertEqual(len(fake.calls), 1)
            self.assertIn("AMBIGUOUS", report.rows[0].status)
            self.assertNotIn("sensitive", str(report))
            self.assertTrue(list(root.rglob("attempt.json")))

    def test_tampered_approval_prevents_call(self):
        args = list(download_fixture())
        args[3] = replace(args[3], max_records=999)
        with tempfile.TemporaryDirectory() as d:
            fake = FakeVendor()
            with self.assertRaises(ValueError):
                acquire(*args, fake, Path(d))
            self.assertFalse(fake.calls)


def seal_fixture():
    plan, _, _, segments, records, p = native_fixture()
    md, custodian, researcher = (key("MARKET_DATA_REVIEWER", "md"),
                                  key("CUSTODIAN", "c"), key("RESEARCHER", "r"))
    proof = sign(md, "apex-native-capture-review", 300,
                 stable_hash((plan.contracts, segments, stable_hash(records))))
    a = admit_native(plan.contracts, segments, records, proof, md[1])
    other = replace(plan, signals=(replace(plan.signals[0], identity="call-2",
                                           event_ms=1100, received_ms=1110),))
    rr = tuple(replace(r, event_ns=r.event_ns+1000*NS, recv_ns=r.recv_ns+1000*NS)
               for r in records)
    ss = rebind_segments(tuple(replace(s, start_ns=s.start_ns+1000*NS,
                                       end_ns=s.end_ns+1000*NS) for s in segments), rr)
    proof2 = sign(md, "apex-native-capture-review", 1300,
                  stable_hash((plan.contracts, ss, stable_hash(rr))))
    b = admit_native(plan.contracts, ss, rr, proof2, md[1])
    sessions = (Session("train", 80*NS, 220*NS, ("call-1",)),)
    hold_sessions = (Session("hold", 1080*NS, 1220*NS, ("call-2",)),)
    # Deliberately make split policy the weaker baseline on this fixture.
    cfg = Config(p, (RunnerPolicy("base", 10, 5, 1, 100, 2),
                     RunnerPolicy("hold", 10, 0, 1, 100, 0)), "MICRO", "base", 0,
                 10000, 1, 1, AccountPolicy("STATIC", 10000, 10000, 1000, 1, 10000))
    values = (HEX, HEX, "source", plan.signals+other.signals, 2, 0, 0)
    roster = Admission(*values, stable_hash(("apex-roster-admission-v1", values)))
    seal = NativeSeal("c", configuration(plan, cfg), roster.report_sha256, 500*NS, 10*NS,
                      commitment(plan, a, sessions), commitment(other, b, hold_sessions),
                      ("call-1",), ("call-2",), ())
    claim = sign(custodian, "apex-native-seal", 1400, stable_hash(seal))
    return seal, claim, custodian, researcher, roster, plan, a, sessions, cfg, other, b, hold_sessions


class SealTests(unittest.TestCase):
    def test_training_and_locked_release(self):
        s, claim, c, r, roster, p, a, sessions, cfg, hp, b, hs = seal_fixture()
        training = train(s, claim, c[1], roster, p, a, sessions, cfg)
        self.assertEqual(training.selected, "hold")
        selected = sign(r, "apex-native-selection", 1500, training.report_sha256)
        rel = NativeRelease(stable_hash(s), training.report_sha256, stable_hash(selected), s.holdout)
        proof = sign(c, "apex-native-release", 1600, stable_hash(rel))
        result = release(s, claim, c[1], training, selected, r[1], rel, proof, roster, hp, b, hs, cfg)
        self.assertEqual(result.status, "RESEARCH_QUALIFIED_FOR_PAPER_REVIEW")
        self.assertFalse(result.authorizes_orders)
        with self.assertRaises(ValueError):
            release(s, claim, c[1], training, selected, r[1], rel, proof, roster, p, a, sessions, cfg)

    def test_mutated_configuration(self):
        s, claim, c, _, roster, p, a, sessions, cfg, *_ = seal_fixture()
        with self.assertRaises(ValueError):
            train(s, claim, c[1], roster, p, a, sessions, replace(cfg, clip_cents=1))


def guard_fixture(live=False, opposing=True):
    plan, *_ = native_fixture()
    limits = tuple(AccountLimit(a, "venue", "LIVE" if live else "PAPER", HEX, 1, 1000,
                                100, 200000, 1000) for a in ("a", "b"))
    states = tuple(AccountState(a, 90, 100000, 1, 0, HEX, True) for a in ("a", "b"))
    actual = (Exposure("p1", "a", "NQH2027", "NQ", 1, 1, "POSITION"),
              Exposure("p2", "b", "MNQH2027", "MNQ", -1 if opposing else 1, 10, "POSITION"))
    proposed = ()
    shocks = tuple(Shock(f"q{i}", a, b) for i, (a, b) in
                   enumerate(((-100, -100), (100, 100), (100, -100), (-100, 100))))
    policy = GuardPolicy(20, 10, 30, 30, 200000, 0)
    reviewer, observer, researcher = (key("ACCOUNT_REVIEWER", "r"), key("PAPER_OBSERVER", "o"),
                                      key("RESEARCHER", "s"))
    rh = stable_hash((limits, plan.contracts, shocks, policy))
    sh = stable_hash((states, actual))
    rule = sign(reviewer, "apex-portfolio-rules", 80, rh)
    state = sign(observer, "apex-portfolio-state", 95, sh)
    proposal = sign(researcher, "apex-portfolio-proposal", 96,
                    stable_hash((rh, sh, proposed)))
    return (limits, states, actual, proposed, plan.contracts, shocks, policy,
            rule, reviewer[1], state, observer[1], proposal, researcher[1], 100)


class PortfolioTests(unittest.TestCase):
    def test_opposing_accounts_no_netting(self):
        result = assess(*guard_fixture())
        self.assertEqual(result.global_gross_micro_equivalent, 20)
        self.assertEqual(result.global_worst_stress_cents, 100000)
        self.assertFalse(result.blockers)
        self.assertFalse(result.authorizes_orders)

    def test_live_and_staleness_block(self):
        result = assess(*guard_fixture(live=True))
        self.assertIn("a:LIVE_ACCOUNT_UNVERIFIED", result.blockers)
        args = list(guard_fixture())
        args[-1] = 150
        self.assertIn("a:STALE_OR_UNRECONCILED", assess(*args).blockers)

    def test_modified_exposure_rejected(self):
        args = list(guard_fixture())
        args[2] = (replace(args[2][0], quantity=2), args[2][1])
        with self.assertRaises(ValueError):
            assess(*args)


class WholePathTests(unittest.TestCase):
    def test_target_does_not_mask_later_breach(self):
        from test_apex_wave7 import runners

        from scorpion.apex_runner_native import account_survival

        original = runners()
        base = next(r for r in original.paths if r.policy == "base" and r.delay_ms == 0
                    and r.stress_ticks == 0)
        bad = next(r for r in original.paths if r.policy == "base" and r.delay_ms == 20
                   and r.stress_ticks == 0)
        bad = replace(bad, signal="call-2", delay_ms=0,
                      marks=tuple(replace(m, ns=m.ns+1000*NS) for m in bad.marks))
        paths = (base, bad)
        material = (original.plan_sha256, original.admission_sha256, original.policy_sha256, paths)
        report = replace(original, paths=paths,
                         report_sha256=stable_hash(("apex-native-runners-v1", material)))
        sessions = (Session("a", 80*NS, 220*NS, ("call-1",)),
                    Session("b", 1080*NS, 1220*NS, ("call-2",)))
        policy = AccountPolicy("STATIC", 3000, 10000, 1000, 1, 10000)
        self.assertEqual(account_survival(report, sessions, policy, "base", 0, 0).status,
                         "MODELED_TARGET")
        self.assertEqual(account_survival(report, sessions, policy, "base", 0, 0,
                                          stop_on_target=False).status, "MODELED_BREACH")


class AttributionTests(unittest.TestCase):
    def test_exact_factorial_identity(self):
        from test_apex_wave7 import runners

        from scorpion.apex_native_attribution import FactorialPolicy, attribute

        plan, *_ = native_fixture()
        result = attribute(plan, runners(), FactorialPolicy("base", "split", 0, 20, 10000))
        cell = result.cells[0]
        self.assertEqual(cell.complete_four_way, 1)
        self.assertEqual(cell.delay.complete_sum_cents, -5000)
        self.assertEqual(cell.exit_policy.complete_sum_cents, -500)
        self.assertEqual(cell.interaction.complete_sum_cents, 500)
        self.assertEqual(cell.combined.complete_sum_cents, -5000)
        self.assertFalse(result.identifies_causal_effects)

    def test_no_missing_cell_reconstruction(self):
        from test_apex_wave7 import runners

        from scorpion.apex_native_attribution import FactorialPolicy, attribute

        plan, *_ = native_fixture()
        with self.assertRaises(ValueError):
            attribute(plan, runners(), FactorialPolicy("absent", "split", 0, 20, 10000))


class LagTests(unittest.TestCase):
    def test_aligned_grid_and_missing_peer(self):
        from scorpion.apex_cross_market import LagPolicy, measure
        from scorpion.apex_futures import Contract

        plan, _, _, segments, records, p = native_fixture()
        plan = replace(plan, contracts=(*plan.contracts,
                                        Contract("ES", "ESH2027", 1, 300000000, 200)))
        nq = segments[0]
        peer = tuple(replace(r, segment="ESH2027", instrument_id=3)
                     for r in records if r.segment == nq.identity)
        es = replace(nq, identity="ESH2027", symbol="ESH2027", instrument_id=3,
                     normalized_records_sha256=stable_hash(peer))
        md = key("MARKET_DATA_REVIEWER", "md")
        segs, rows = (*segments, es), (*records, *peer)
        proof = sign(md, "apex-native-capture-review", 300,
                     stable_hash((plan.contracts, segs, stable_hash(rows))))
        capture = admit_native(plan.contracts, segs, rows, proof, md[1])
        policy = LagPolicy(100*NS, 190*NS, 10*NS, 1, 4)
        result = measure(plan, capture, p, policy, "NQH2027", "ESH2027")
        zero = result.cells[1]
        self.assertEqual(zero.status, "DESCRIPTIVE_ONLY")
        self.assertEqual(zero.signed_r_squared.numerator, 1)
        self.assertFalse(result.establishes_causal_lead_lag)
        proof = sign(md, "apex-native-capture-review", 300,
                     stable_hash((plan.contracts, segments, stable_hash(records))))
        capture = admit_native(plan.contracts, segments, records, proof, md[1])
        result = measure(plan, capture, p, policy, "NQH2027", "ESH2027")
        self.assertTrue(all(c.status == "INSUFFICIENT" for c in result.cells))


class FrontierTests(unittest.TestCase):
    def test_scale_stress(self):
        from test_apex_wave6 import native_admit

        from scorpion.apex_capacity_frontier import frontier
        from scorpion.apex_crowding import CapacityPolicy, CohortArrival

        plan, _, _, segments, records, p = native_fixture()
        capture = native_admit(plan, segments, records)
        result = frontier(plan, capture, p, (CohortArrival("a", 0, 10, 1),),
                          CapacityPolicy("MICRO", 5000, 0, 20*NS), (1, 2, 3), 8000)
        self.assertEqual([x.allocated for x in result.points], [10, 15, 15])
        self.assertEqual(result.first_below_threshold, 2)
        self.assertFalse(result.estimates_real_capacity)


class ReadinessTests(unittest.TestCase):
    def test_join_reports_and_never_authorize(self):
        from scorpion.apex_native_readiness import ReadinessPolicy, review
        from scorpion.apex_native_seal import Cell, Holdout
        from scorpion.apex_paper_evidence import PaperQualification, TradeAudit
        from scorpion.apex_transfer import Rational

        cells = (Cell(0, 2, 2, Rational(1, 1), Rational(1, 1), 1000, 500,
                      "MODELED_TARGET", "MODELED_TARGET", 2),)
        hm = (HEX, HEX, HEX, "runner", cells, "RESEARCH_QUALIFIED_FOR_PAPER_REVIEW")
        holdout = Holdout(*hm, stable_hash(("apex-native-holdout-v1", hm)))
        rows = tuple(TradeAudit(f"i{i}", "ROUND_TRIP_RECONCILED", 1, 1, 50, 0, 1)
                     for i in range(2))
        pm = (HEX, HEX, holdout.report_sha256, HEX,
              "DECLARED_PAPER_ROUND_TRIPS_RECONCILED", rows, (), 100, 1, 0)
        paper = PaperQualification(*pm, stable_hash(("apex-paper-qualification-v1", pm)))
        risk = assess(*guard_fixture())
        policy = ReadinessPolicy(2, 2, 2, 1000, 1000, 10)
        c, o, r = key("CUSTODIAN", "c"), key("PAPER_OBSERVER", "o"), key("ACCOUNT_REVIEWER", "r")
        hc = sign(c, "apex-native-holdout-review", 50, holdout.report_sha256)
        pc = sign(o, "apex-native-paper-review", 70, paper.report_sha256)
        rc = sign(r, "apex-native-risk-review", 101,
                  stable_hash((holdout.report_sha256, paper.report_sha256,
                               risk.report_sha256, stable_hash(policy))))
        args = (holdout, paper, risk, policy, hc, c[1], pc, o[1], rc, r[1])
        report = review(*args, 102)
        self.assertEqual(report.disposition, "EVIDENCE_READY_FOR_INDEPENDENT_HUMAN_REVIEW")
        self.assertFalse(report.authorizes_live_activation)
        self.assertFalse(report.authorizes_orders)
        self.assertIn("STALE_REVIEW", review(*args, 112).blockers)
        with self.assertRaises(ValueError):
            review(holdout, replace(paper, reconciled_cents=1), *args[2:], 102)
