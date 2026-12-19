from __future__ import annotations

import csv
import hashlib
import io
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_apex_frontier import fixture
from test_apex_wave4 import lab_fixture

from scorpion.apex_acquisition import (
    AcquisitionPolicy,
    Estimate,
    InstrumentBinding,
    plan_acquisition,
    review_budget,
)
from scorpion.apex_attestation import Claim, TrustKey, signing_bytes
from scorpion.apex_evidence_envelope import ExactMean
from scorpion.apex_paper_evidence import AccountRule, Intent, Journal, PaperFill, qualify_paper
from scorpion.apex_readiness import ReadinessPolicy, assess_readiness
from scorpion.apex_roster import (
    Admission,
    Disposition,
    SourceFile,
    _archive_clock,
    admit_roster,
    inspect_sources,
)
from scorpion.apex_sealed_lab import (
    LockedCell,
    LockedReport,
    Release,
    Seal,
    commitment,
    configuration,
    evaluate_released,
    train_locked,
)
from scorpion.apex_wave5_cli import _execute
from scorpion.provenance import stable_hash

HEX = "a"*64


def key(role, name):
    private = Ed25519PrivateKey.generate()
    return private, TrustKey(name, role, private.public_key().public_bytes_raw().hex())


def sign(pair, domain, time, value):
    private, public = pair
    encoded = signing_bytes(public.key_id, domain, time, value)
    return Claim(public.key_id, domain, time, value, private.sign(encoded).hex())


def source():
    stream = io.StringIO(newline="")
    fields = ("channel", "date", "time_et", "ticker", "side", "strike", "expiry",
              "entry_price", "target", "stop", "exit_or_update_pct", "outcome", "raw_text")
    writer = csv.writer(stream)
    writer.writerow(fields)
    for channel, ticker, side in (("one", "QQQ", "CALL"), ("two", "QQQ", "C"),
                                  ("one", "SPY", "PUT"), ("one", "ABC", "CALL")):
        writer.writerow((channel, "2026-12-01", "09:31", ticker, side, "500", "12/01",
                         "2", "", "", "", "", "private raw example"))
    content = stream.getvalue().encode()
    return SourceFile("calls.csv", hashlib.sha256(content).hexdigest(), content)


def reviewed():
    inv = inspect_sources((source(),))
    a, b, c = inv.candidates
    event = a.archive_start_ms+500
    rows = (Disposition(a.identity, "INCLUDE", "message-1", event, event+100, None, HEX, "ORIGINAL"),
            Disposition(b.identity, "DUPLICATE", "message-1", None, None, a.identity, HEX,
                        "CROSSPOST"),
            Disposition(c.identity, "EXCLUDE", None, None, None, None, HEX, "NOT_DIRECTIONAL"))
    reviewer = key("SOURCE_REVIEWER", "source")
    claim = sign(reviewer, "apex-roster-review", event+1000,
                 stable_hash((inv.report_sha256, tuple(sorted(rows, key=lambda d: d.row)))))
    return inv, rows, claim, reviewer


def acquisition_fixture():
    plan, _, _ = fixture()
    policy = AcquisitionPolicy(("mbp-1", "trades"), 10, 0, 1000, 100, 100000, 1000000, 100)
    bindings = tuple(InstrumentBinding(c.symbol, index+1, c.start_ms, c.end_ms, HEX)
                     for index, c in enumerate(plan.contracts))
    return plan, bindings, policy


def cohort_fixture():
    plan, tape, fp, windows, candidates, policy = lab_fixture()
    train = replace(plan, signals=plan.signals[:2])
    holdout = replace(plan, signals=plan.signals[2:])
    train_tape = tuple(q for q in tape if q.received_ms < 1500)
    holdout_tape = tuple(q for q in tape if q.received_ms > 1500)
    material = (HEX, HEX, "source", plan.signals, 3, 0, 0)
    admission = Admission(*material, stable_hash(("apex-roster-admission-v1", material)))
    seal = Seal("campaign", configuration(train, fp, candidates, policy), admission.report_sha256,
                commitment(train, train_tape, windows[:2]),
                commitment(holdout, holdout_tape, windows[2:]),
                policy.split_ms, tuple(sorted(s.identity for s in train.signals)),
                tuple(s.identity for s in holdout.signals), ())
    custodian = key("CUSTODIAN", "custodian")
    researcher = key("RESEARCHER", "researcher")
    seal_claim = sign(custodian, "apex-cohort-seal", 3000, stable_hash(seal))
    training = train_locked(seal, seal_claim, custodian[1], admission, train, train_tape,
                            windows[:2], fp, candidates, policy)
    choice = sign(researcher, "apex-training-selection", 3100, training.report_sha256)
    release = Release(stable_hash(seal), training.report_sha256, stable_hash(choice), seal.holdout)
    release_claim = sign(custodian, "apex-holdout-release", 3200, stable_hash(release))
    args = (seal, seal_claim, custodian[1], training, choice, researcher[1], release, release_claim,
            admission, holdout, holdout_tape, windows[2:], fp, candidates, policy)
    return args, train, train_tape, windows[:2], custodian, researcher


def paper_fixture():
    rule = AccountRule("paper-A", "sim-venue", "PAPER", 10, 1000, 4, 10000, True, HEX)
    intent = Intent("order-thesis", "call-1", "NQ", "NQH2027", 1, 2, 110, 300, 1000)
    fills = (PaperFill("f1", "o1", intent.identity, "ENTRY", 1, 1, 1001, 100, 120, 125),
             PaperFill("f2", "o1", intent.identity, "ENTRY", 1, 1, 1002, 100, 121, 126),
             PaperFill("f3", "o2", intent.identity, "EXIT", -1, 2, 1005, 200, 200, 205))
    journal = Journal("campaign", rule.account_id, rule.venue, "PAPER", HEX, HEX,
                      stable_hash((intent,)), 100, 400, len(fills), 0, 0, 0, 0, 3100, HEX)
    return (journal, (intent,), fills, rule, key("PAPER_OBSERVER", "obs"),
            key("ACCOUNT_REVIEWER", "acct"))


def paper_result(journal, intents, fills, rule, observer, reviewer):
    return qualify_paper(journal, intents, fills,
                         sign(observer, "apex-paper-execution-export", 500,
                              stable_hash((journal, fills))),
                         observer[1], rule,
                         sign(reviewer, "apex-paper-account-rules", 90, stable_hash(rule)),
                         sign(reviewer, "apex-paper-intent-roster", 95,
                              stable_hash((journal.campaign, journal.account_id,
                                           journal.seal_sha256, journal.strategy_evidence_sha256,
                                           intents))), reviewer[1])


class RosterTests(unittest.TestCase):
    def test_real_shape_no_raw_text_in_inventory(self):
        inv = inspect_sources((source(),))
        self.assertEqual((inv.total_rows, inv.out_of_scope, len(inv.candidates)), (4, 1, 3))
        self.assertEqual((inv.correlated_groups, inv.correlated_rows), (1, 2))
        self.assertNotIn("private raw example", str(asdict(inv)))
        self.assertFalse(inv.authenticates_original_receipt)

    def test_dst_and_missing_clock(self):
        self.assertEqual(_archive_clock("2026-11-01", "01:30")[2],
                         "DST_AMBIGUOUS_OR_GAP")
        self.assertEqual(_archive_clock("2026-03-08", "02:30")[2],
                         "DST_AMBIGUOUS_OR_GAP")
        self.assertEqual(_archive_clock("2026-12-01", "")[2], "MISSING")
        self.assertEqual(_archive_clock("2026-12-01", "09:31")[2], "ARCHIVE_CLOCK_ONLY")

    def test_signed_full_review_and_duplicate(self):
        inv, rows, claim, reviewer = reviewed()
        result = admit_roster(inv, rows, claim, reviewer[1])
        self.assertEqual((result.included, result.duplicates, result.excluded), (1, 1, 1))
        self.assertEqual(result.signals[0].identity, "message-1")
        self.assertFalse(result.independently_verifies_original_messages)
        self.assertFalse(result.authorizes_orders)

    def test_missing_or_tampered_review_refused(self):
        inv, rows, claim, reviewer = reviewed()
        for changed in (rows[:-1], (replace(rows[0], reason="WRONG"), *rows[1:])):
            with self.assertRaises(ValueError):
                admit_roster(inv, changed, claim, reviewer[1])
        with self.assertRaises(ValueError):
            admit_roster(inv, rows, claim, key("SOURCE_REVIEWER", "source")[1])

    def test_signed_duplicate_must_point_to_included_row(self):
        inv, rows, claim, reviewer = reviewed()
        bad = (rows[0], replace(rows[1], canonical_row=rows[2].row), rows[2])
        signed = sign(reviewer, claim.domain, claim.signed_ms,
                      stable_hash((inv.report_sha256, tuple(sorted(bad, key=lambda d: d.row)))))
        with self.assertRaises(ValueError):
            admit_roster(inv, bad, signed, reviewer[1])

    def test_cli_admission(self):
        inv, rows, claim, reviewer = reviewed()
        result = _execute("admit", {"inventory": asdict(inv), "decisions": [asdict(r) for r in rows],
                                   "claim": asdict(claim)}, Path("."), {"source": reviewer[1]})
        self.assertEqual(result.included, 1)


class AcquisitionTests(unittest.TestCase):
    def test_merge_and_exact_budget(self):
        plan, bindings, policy = acquisition_fixture()
        plan = replace(plan, signals=(*plan.signals, replace(plan.signals[0], identity="call-2")))
        result = plan_acquisition(plan, bindings, policy)
        self.assertEqual(len(result.requests), 4)
        self.assertEqual(result.unmerged_symbol_ms, 2*result.merged_symbol_ms)
        self.assertTrue(all(len(r.signals) == 2 for r in result.requests))
        estimates = tuple(Estimate(r.identity, 100, 20000, 1000, 10, HEX) for r in result.requests)
        review = review_budget(result, policy, estimates, 150)
        self.assertEqual(review.status, "ESTIMATES_WITHIN_DECLARED_CAPS")
        self.assertEqual(review.total_microusd, 80000)
        self.assertFalse(review.authorizes_download)
        self.assertFalse(review.guarantees_final_charge)

    def test_missing_stale_and_budget(self):
        plan, bindings, policy = acquisition_fixture()
        result = plan_acquisition(plan, bindings, policy)
        estimates = tuple(Estimate(r.identity, 100, 100001, 1000, 10, HEX)
                          for r in result.requests[:-1])
        review = review_budget(result, policy, estimates, 250)
        self.assertEqual(set(review.blockers),
                         {"MISSING_ESTIMATES", "STALE_OR_FUTURE_ESTIMATE", "COST_CAP"})

    def test_missing_dated_mapping_and_request_limit(self):
        plan, bindings, policy = acquisition_fixture()
        result = plan_acquisition(plan, bindings[:1], policy)
        self.assertEqual(result.gaps[0].reason, "INSTRUMENT_DEFINITION_UNAVAILABLE")
        self.assertEqual(review_budget(result, policy, (), 150).status, "BLOCKED")
        with self.assertRaises(ValueError):
            plan_acquisition(plan, bindings, replace(policy, max_requests=1))

    def test_peer_context_requires_both_index_families(self):
        plan, bindings, policy = acquisition_fixture()
        result = plan_acquisition(plan, bindings, replace(policy, peer_context=True))
        self.assertEqual(result.gaps[0].reason, "DATED_CONTRACT_WINDOW_UNAVAILABLE")
        self.assertFalse(result.requests)

    def test_estimate_not_reusable_for_other_request(self):
        plan, bindings, policy = acquisition_fixture()
        result = plan_acquisition(plan, bindings, policy)
        with self.assertRaises(ValueError):
            review_budget(result, policy, (Estimate(HEX, 100, 1, 1, 1, HEX),), 150)


class SealTests(unittest.TestCase):
    def test_training_only_choice_fails_on_unseen_holdout(self):
        args, *_ = cohort_fixture()
        result = evaluate_released(*args)
        self.assertEqual(result.selected, "GATE")
        self.assertEqual(result.cells[0].clipped_lower.numerator2, -5200)
        self.assertFalse(result.proves_secret_holdout)
        self.assertFalse(result.authorizes_promotion)

    def test_holdout_mutations_refused(self):
        args, *_ = cohort_fixture()
        for index, changed in ((10, args[10][:-1]), (14, replace(args[14], loss_cents=1))):
            bad = list(args)
            bad[index] = changed
            with self.assertRaises(ValueError):
                evaluate_released(*bad)

    def test_release_before_selection_refused_with_valid_signature(self):
        args, _, _, _, custodian, _ = cohort_fixture()
        bad = list(args)
        bad[7] = sign(custodian, "apex-holdout-release", 3050, stable_hash(args[6]))
        with self.assertRaises(ValueError):
            evaluate_released(*bad)

    def test_train_input_with_future_tape_refused_even_if_sealed(self):
        args, train, tape, windows, custodian, _ = cohort_fixture()
        contaminated = (*tape, *args[10])
        seal = replace(args[0], training=commitment(train, contaminated, windows))
        claim = sign(custodian, "apex-cohort-seal", 3000, stable_hash(seal))
        with self.assertRaises(ValueError):
            train_locked(seal, claim, custodian[1], args[8], train, contaminated,
                         windows, args[12], args[13], args[14])

    def test_full_partition_cannot_omit_admitted_signal(self):
        args, train, tape, windows, custodian, _ = cohort_fixture()
        seal = replace(args[0], holdout_ids=("nonexistent",))
        claim = sign(custodian, "apex-cohort-seal", 3000, stable_hash(seal))
        with self.assertRaises(ValueError):
            train_locked(seal, claim, custodian[1], args[8], train, tape,
                         windows, args[12], args[13], args[14])


class PaperTests(unittest.TestCase):
    def test_partial_fill_round_trip_and_slippage(self):
        result = paper_result(*paper_fixture())
        self.assertEqual(result.status, "DECLARED_PAPER_ROUND_TRIPS_RECONCILED")
        self.assertEqual(result.reconciled_cents, 3100)
        self.assertEqual(result.rows[0].entry_slippage_cents, 1500)
        self.assertEqual(result.maximum_contracts, 2)
        self.assertFalse(result.verifies_actual_broker_connection)

    def test_incomplete_or_broker_mismatch_blocks(self):
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        result = paper_result(journal, intents, fills[:-1], rule, observer, reviewer)
        self.assertIn("INCOMPLETE_INTENT", result.blockers)
        self.assertIn("FILL_COUNT_MISMATCH", result.blockers)
        result = paper_result(replace(journal, broker_net_cents=3101), intents, fills,
                              rule, observer, reviewer)
        self.assertIn("BROKER_NET_MISMATCH", result.blockers)

    def test_risk_constraint_or_nonflat_account_blocks(self):
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        r = paper_result(replace(journal, closing_orders=1), intents, fills,
                         replace(rule, max_contracts=1), observer, reviewer)
        self.assertEqual(set(r.blockers),
                         {"ACCOUNT_NOT_FLAT_OR_ORDERS_OPEN", "CONTRACT_LIMIT_BREACH"})

    def test_duplicate_fill_and_live_rejected(self):
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        with self.assertRaises(ValueError):
            paper_result(journal, intents, (*fills, fills[0]), rule, observer, reviewer)
        with self.assertRaises(ValueError):
            replace(journal, environment="LIVE")

    def test_order_identity_and_time_rejected(self):
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        wrong = (*fills[:-1], replace(fills[-1], order_id=fills[0].order_id))
        with self.assertRaises(ValueError):
            paper_result(journal, intents, wrong, rule, observer, reviewer)
        with self.assertRaises(ValueError):
            paper_result(journal, intents, (replace(fills[0], executed_ms=109), *fills[1:]),
                         rule, observer, reviewer)


class ReadinessTests(unittest.TestCase):
    def test_signed_negative_holdout_stays_blocked_after_reconciled_paper(self):
        args, _, _, _, custodian, _ = cohort_fixture()
        holdout = evaluate_released(*args)
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        journal = replace(journal, seal_sha256=holdout.seal_sha256,
                          strategy_evidence_sha256=holdout.report_sha256)
        paper = paper_result(journal, intents, fills, rule, observer, reviewer)
        policy = ReadinessPolicy(2, 2, 10000)
        packet = assess_readiness(holdout, paper, policy,
                                  sign(custodian, "apex-holdout-review", 3300, holdout.report_sha256),
                                  custodian[1],
                                  sign(observer, "apex-paper-review", 3400, paper.report_sha256),
                                  observer[1])
        self.assertIn("NONPOSITIVE_HOLDOUT_CONTRAST", packet.blockers)
        self.assertIn("PAPER_SAMPLE_FLOOR", packet.blockers)
        self.assertEqual(packet.disposition, "BLOCKED")
        self.assertFalse(packet.authorizes_promotion)

    def test_positive_synthetic_packet_still_has_no_promotion_authority(self):
        # Hand-constructed normalized holdout fixture tests packet logic only.
        cell = LockedCell(0, 2, 2, 0, 4000, 2000, ExactMean(2000, 2), ExactMean(2000, 2),
                          "NO_OBSERVED_BREACH", "NO_OBSERVED_BREACH", 100, 100)
        values = (HEX, HEX, HEX, "CANDIDATE", (cell,), HEX)
        holdout = LockedReport(*values, stable_hash(("apex-locked-holdout-v1", values)))
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        second = replace(intents[0], identity="second", created_ms=210, expires_ms=390)
        intents = (*intents, second)
        fills = (*fills, *(replace(f, fill_id="second-"+f.fill_id, order_id="second-"+f.order_id,
                                   intent="second", executed_ms=f.executed_ms+100,
                                   received_ms=f.received_ms+100) for f in fills))
        journal = replace(journal, strategy_evidence_sha256=holdout.report_sha256,
                          intent_sha256=stable_hash(intents), declared_fills=len(fills),
                          broker_net_cents=6200)
        paper = paper_result(journal, intents, fills, rule, observer, reviewer)
        custodian = key("CUSTODIAN", "holdout")
        packet = assess_readiness(holdout, paper, ReadinessPolicy(2, 2, 10000),
                                  sign(custodian, "apex-holdout-review", 3300, holdout.report_sha256),
                                  custodian[1],
                                  sign(observer, "apex-paper-review", 3400, paper.report_sha256),
                                  observer[1])
        self.assertEqual(packet.disposition, "DESCRIPTIVE_EVIDENCE_READY_FOR_HUMAN_REVIEW")
        self.assertFalse(packet.authorizes_promotion)
        self.assertFalse(packet.authorizes_orders)

    def test_unrelated_paper_report_refused(self):
        args, _, _, _, custodian, _ = cohort_fixture()
        holdout = evaluate_released(*args)
        journal, intents, fills, rule, observer, reviewer = paper_fixture()
        paper = paper_result(journal, intents, fills, rule, observer, reviewer)
        with self.assertRaises(ValueError):
            assess_readiness(holdout, paper, ReadinessPolicy(2, 2, 10000),
                             sign(custodian, "apex-holdout-review", 3300, holdout.report_sha256),
                             custodian[1],
                             sign(observer, "apex-paper-review", 3400, paper.report_sha256),
                             observer[1])


if __name__ == "__main__":
    unittest.main()
