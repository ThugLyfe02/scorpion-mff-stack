from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from test_apex_frontier import fixture
from test_apex_wave5 import HEX, key, sign, source

from scorpion.apex_campaign import (
    GENESIS,
    STAGES,
    Checkpoint,
    Transition,
    append_transition,
    audit_journal,
    create_journal,
    trust_hash,
)
from scorpion.apex_frontier import analyze_frontier
from scorpion.apex_native import (
    NS,
    TICK_NANO,
    NativePolicy,
    NativeRecord,
    Segment,
    admit_native,
    replay_native,
)
from scorpion.apex_receipt_bridge import (
    DISCORD_EPOCH_MS,
    ChannelBinding,
    Link,
    Message,
    Receipt,
    ReceiptPolicy,
    corroborate,
)
from scorpion.apex_roster import inspect_sources
from scorpion.apex_surveillance import (
    Pair,
    SessionEvidence,
    SessionRoster,
    SignedSession,
    SurveillancePolicy,
    monitor,
)
from scorpion.provenance import stable_hash


def native_fixture():
    plan, tape, fp = fixture()
    records = []
    segments = []
    for index, c in enumerate(plan.contracts, 1):
        quotes = [q for q in tape if q.symbol == c.symbol]
        rows = tuple(NativeRecord(c.symbol, i, 1, index, i*5, q.event_ms*NS, q.received_ms*NS,
                                  128, 0, q.bid*TICK_NANO, q.ask*TICK_NANO, q.bid_size, q.ask_size)
                     for i, q in enumerate(quotes, 1))
        segments.append(Segment(c.symbol, c.symbol, 1, index, 80*NS, 220*NS,
                                len(rows), HEX, stable_hash(rows), HEX))
        records.extend(rows)
    policy = NativePolicy(0, plan.max_age_ms*NS, plan.max_gap_ms*NS, plan.max_wait_ms*NS)
    return plan, tape, fp, tuple(segments), tuple(records), policy


def native_admit(plan, segments, records):
    reviewer = key("MARKET_DATA_REVIEWER", "md")
    claim = sign(reviewer, "apex-native-capture-review", 300,
                 stable_hash((plan.contracts, segments, stable_hash(records))))
    return admit_native(plan.contracts, segments, records, claim, reviewer[1])


def rebind_segments(segments, records):
    return tuple(replace(s, declared_records=sum(r.segment == s.identity for r in records),
                         normalized_records_sha256=stable_hash(tuple(
                             r for r in records if r.segment == s.identity))) for s in segments)


def snowflake(ms, offset=1):
    return str(((ms-DISCORD_EPOCH_MS) << 22)+offset)


def receipt_fixture():
    inv = inspect_sources((source(),))
    row = inv.candidates[2]
    when = row.archive_start_ms+100
    message = Message(snowflake(when), snowflake(when-1), snowflake(when-2),
                      when, None, HEX, HEX)
    receipt = Receipt(message.message_id, "collector", when+50, 1, 5, HEX, HEX)
    channel = ChannelBinding(row.source, message.guild_id, message.channel_id)
    links = (Link(row.identity, message.message_id, HEX),)
    policy = ReceiptPolicy("collector", 10, 100)
    return inv, (message,), (receipt,), (channel,), links, policy, when


def bridge(args):
    inv, messages, receipts, channels, links, policy, when = args
    reviewer = key("SOURCE_REVIEWER", "source")
    observer = key("SOURCE_OBSERVER", "observer")
    return corroborate(inv, messages, receipts, channels, links, policy,
                       sign(reviewer, "apex-original-message-export", when+200,
                            stable_hash((inv.report_sha256, messages, channels, links))),
                       reviewer[1],
                       sign(observer, "apex-message-receipt-export", when+200,
                            stable_hash((policy.observer_id, receipts))), observer[1])


class NativeTests(unittest.TestCase):
    def test_millisecond_aligned_differential(self):
        plan, tape, fp, segments, records, policy = native_fixture()
        admission = native_admit(plan, segments, records)
        self.assertTrue(all(not a.blockers for a in admission.audits))
        result = replay_native(plan, admission, fp, policy)
        baseline = analyze_frontier(plan, tape, fp)
        lookup = {(r.signal, r.root, r.arm, r.delay_ms, r.stress_ticks): r for r in baseline.rows}
        for row in result.rows:
            other = lookup[(row.signal, row.root, row.arm, row.delay_ms, row.stress_ticks)]
            self.assertEqual(row.status, other.status)
            self.assertEqual(row.net2, other.net2)
            if other.entry_ms is not None:
                self.assertEqual(row.entry_ns, other.entry_ms*NS)
        self.assertFalse(result.verifies_actual_fills)

    def test_submillisecond_records_preserved(self):
        plan, _, fp, segments, records, policy = native_fixture()
        first = records[0]
        additional = replace(first, ordinal=2, venue_sequence=first.venue_sequence+1,
                             event_ns=first.event_ns+1, recv_ns=first.recv_ns+1)
        records = (first, additional, *(replace(r, ordinal=r.ordinal+1)
                                        if r.segment == first.segment else r for r in records[1:]))
        report = native_admit(plan, rebind_segments(segments, records), records)
        self.assertEqual(report.audits[0].terminal_snapshots, segments[0].declared_records+1)
        self.assertEqual(report.audits[0].blockers, ())
        rows = replay_native(plan, report, fp, policy).rows
        self.assertTrue(any(r.status == "MODELED" for r in rows))

    def test_bad_flags_and_exact_ties_block_only_affected_segment(self):
        plan, _, _, segments, records, _ = native_fixture()
        changed = (replace(records[0], flags=132), *records[1:])
        result = native_admit(plan, rebind_segments(segments, changed), changed)
        self.assertIn("BAD_OR_UNREVIEWED_VENDOR_FLAGS", result.audits[0].blockers)
        self.assertIsNone(result.audits[0].snapshots)
        self.assertFalse(result.audits[1].blockers)
        tie = (records[0], replace(records[1], recv_ns=records[0].recv_ns,
                                  event_ns=records[0].event_ns), *records[2:])
        result = native_admit(plan, rebind_segments(segments, tie), tie)
        self.assertIn("EXACT_RECEIPT_TIE", result.audits[0].blockers)

    def test_intermediate_event_not_executable(self):
        plan, _, _, segments, records, _ = native_fixture()
        first = replace(records[0], flags=0, bid_nano=0)
        second = replace(records[1], event_ns=first.event_ns,
                         venue_sequence=first.venue_sequence)
        changed = (first, second, *records[2:])
        result = native_admit(plan, rebind_segments(segments, changed), changed)
        self.assertEqual(result.audits[0].blockers, ())
        self.assertEqual(result.audits[0].terminal_snapshots, segments[0].declared_records-1)

    def test_missing_terminal_and_digest(self):
        plan, _, _, segments, records, _ = native_fixture()
        changed = (replace(records[0], flags=0), *records[1:])
        result = native_admit(plan, segments, changed)
        self.assertIn("UNTERMINATED_VENDOR_EVENT", result.audits[0].blockers)
        self.assertIn("NORMALIZED_EXPORT_DIGEST_MISMATCH", result.audits[0].blockers)

    def test_no_cross_segment_and_lag(self):
        plan, _, fp, segments, records, policy = native_fixture()
        report = native_admit(plan, segments, records)
        lag = replay_native(plan, report, fp, replace(policy, modeled_capture_lag_ns=40*NS))
        self.assertTrue(all(r.status == "SEGMENT_UNKNOWN" for r in lag.rows))
        blocked = native_admit(plan, segments, records[:-1])
        rows = replay_native(plan, blocked, fp, policy).rows
        self.assertTrue(all(r.status == "SEGMENT_UNKNOWN" for r in rows if r.root == "MNQ"))


class ReceiptTests(unittest.TestCase):
    def test_upper_receipt_bound_and_no_auto_admission(self):
        args = receipt_fixture()
        report = bridge(args)
        self.assertEqual(len(report.proposed_inclusions), 1)
        self.assertEqual(report.proposed_inclusions[0].received_ms, args[-1]+55)
        self.assertFalse(report.verifies_discord_api)
        self.assertEqual(report.authority, "PROPOSED_SOURCE_REVIEW_ONLY")

    def test_edited_message_and_content_mismatch(self):
        args = list(receipt_fixture())
        args[1] = (replace(args[1][0], edited_ms=args[-1]+1),)
        self.assertFalse(bridge(args).proposed_inclusions)
        self.assertEqual(bridge(args).rows[-1].status, "EDIT_HISTORY_REQUIRED")
        args = list(receipt_fixture())
        args[2] = (replace(args[2][0], observed_content_sha256="b"*64),)
        self.assertEqual(bridge(args).rows[-1].status, "RECEIPT_OR_CONTENT_UNCERTAIN")

    def test_duplicates_and_uncertain_time(self):
        args = list(receipt_fixture())
        args[4] = (*args[4], replace(args[4][0], row=args[0].candidates[0].identity))
        report = bridge(args)
        self.assertFalse(report.proposed_inclusions)
        self.assertEqual(report.rows[-1].status, "DUPLICATE_REVIEW_REQUIRED")
        args = list(receipt_fixture())
        args[2] = (replace(args[2][0], clock_error_ms=100),)
        self.assertFalse(bridge(args).proposed_inclusions)

    def test_snowflake_mismatch_refused(self):
        args = receipt_fixture()
        with self.assertRaises(ValueError):
            replace(args[1][0], created_ms=args[-1]+1)


def journal_keys():
    return {role: key(role, role) for role in sorted({role for _, role in STAGES})}


def add(path, keys, stage, sequence, parent, now=100, artifact=None):
    t = Transition("campaign", sequence, parent, stage,
                   artifact or stable_hash(("artifact", sequence)), now-1, now+100)
    role = dict(STAGES) | {"SUSPENDED": "CUSTODIAN"}
    signer = keys[role[stage]]
    claim = sign(signer, "apex-campaign-transition", now, stable_hash(t))
    result = append_transition(path, "campaign", tuple(k[1] for k in keys.values()), t, claim, now)
    return result, t, claim


class JournalTests(unittest.TestCase):
    def test_complete_campaign_and_checkpoint(self):
        keys = journal_keys()
        public = tuple(k[1] for k in keys.values())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"journal.db"
            create_journal(path, "campaign", public)
            head = GENESIS
            for n, (stage, _) in enumerate(STAGES, 1):
                report, _, _ = add(path, keys, stage, n, head, now=100+n*100)
                head = report.head_sha256
            self.assertEqual(report.stage, "HUMAN_REVIEW_PACKET")
            checkpoint = Checkpoint("campaign", len(STAGES), head, trust_hash(public))
            claim = sign(keys["CUSTODIAN"], "apex-campaign-checkpoint", 2000, stable_hash(checkpoint))
            audited = audit_journal(path, "campaign", public, checkpoint, claim)
            self.assertTrue(audited.checkpoint_verified)
            self.assertFalse(audited.authorizes_orders)
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("DELETE FROM entries WHERE seq=?", (len(STAGES),))
            with self.assertRaises(ValueError):
                audit_journal(path, "campaign", public, checkpoint, claim)

    def test_idempotent_conflict_and_terminal_suspend(self):
        keys = journal_keys()
        public = tuple(k[1] for k in keys.values())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"journal.db"
            create_journal(path, "campaign", public)
            report, t, claim = add(path, keys, "CREATED", 1, GENESIS)
            self.assertEqual(append_transition(path, "campaign", public, t, claim, 101), report)
            with self.assertRaises(ValueError):
                add(path, keys, "SOURCE_REVIEWED", 1, GENESIS)
            stop, _, _ = add(path, keys, "SUSPENDED", 2, report.head_sha256, 200)
            with self.assertRaises(ValueError):
                add(path, keys, "ACQUISITION_REVIEWED", 3, stop.head_sha256, 300)

    def test_atomic_competing_writers(self):
        keys = journal_keys()
        public = tuple(k[1] for k in keys.values())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"journal.db"
            create_journal(path, "campaign", public)
            report, _, _ = add(path, keys, "CREATED", 1, GENESIS)

            def try_write(index):
                try:
                    add(path, keys, "SOURCE_REVIEWED", 2, report.head_sha256, 200,
                        stable_hash(index))
                    return True
                except ValueError:
                    return False

            with ThreadPoolExecutor(max_workers=4) as executor:
                successes = list(executor.map(try_write, range(4)))
            self.assertEqual(sum(successes), 1)
            self.assertEqual(len(audit_journal(path, "campaign", public).entries), 2)

    def test_tampered_row_and_wrong_role_refused(self):
        keys = journal_keys()
        public = tuple(k[1] for k in keys.values())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"journal.db"
            create_journal(path, "campaign", public)
            t = Transition("campaign", 1, GENESIS, "CREATED", HEX, 1, 200)
            wrong = sign(keys["RESEARCHER"], "apex-campaign-transition", 100, stable_hash(t))
            with self.assertRaises(ValueError):
                append_transition(path, "campaign", public, t, wrong, 100)
            add(path, keys, "CREATED", 1, GENESIS)
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("UPDATE entries SET digest=?", (HEX,))
            with self.assertRaises(ValueError):
                audit_journal(path, "campaign", public)


def surveillance_fixture(n=8, missing=False, favourable=False):
    policy = SurveillancePolicy(HEX, "b"*64, 100, 1000, 0, 2, 50)
    roster = tuple(SessionRoster(f"session-{i}", 1000+i*100, 1050+i*100, 1080+i*100,
                                 (f"signal-{i}",)) for i in range(n))
    custodian = key("CUSTODIAN", "c")
    observer = key("PAPER_OBSERVER", "p")
    campaign = stable_hash((roster, policy))
    seal = sign(custodian, "apex-surveillance-seal", 900, campaign)
    values = []
    for r in roster:
        pair = Pair(r.signal_ids[0], None if missing else (200 if favourable else -200),
                    None if missing else 0)
        evidence = SessionEvidence(campaign, r.identity, (pair,), HEX,
                                   "MISSING_OR_UNRECONCILED" if missing else "RECONCILED")
        values.append(SignedSession(evidence, sign(observer, "apex-surveillance-session",
                                                   r.end_ms+1, stable_hash(evidence))))
    return roster, policy, seal, custodian[1], tuple(values), observer[1], roster[-1].end_ms+10


class MonitorTests(unittest.TestCase):
    def test_decaying_candidate_advisory_threshold(self):
        report = monitor(*surveillance_fixture())
        self.assertEqual(report.disposition, "SUSPENSION_REVIEW_REQUESTED")
        self.assertTrue(any("CONDITIONAL_DECAY_E_THRESHOLD" in p.alerts for p in report.points))
        self.assertFalse(report.conditional_assumptions_verified)
        self.assertFalse(report.authorizes_venue_suspension)

    def test_favourable_no_alarm_and_prefix_stability(self):
        args = surveillance_fixture(favourable=True)
        result = monitor(*args)
        self.assertEqual(result.disposition, "COMPLETE_NO_DECLARED_ALERT")
        prefix = monitor(*args[:4], args[4][:2], *args[5:])
        self.assertEqual(prefix.points, result.points[:2])
        self.assertTrue(prefix.overdue_sessions)

    def test_missingness_never_counts_as_adverse_betting_evidence(self):
        report = monitor(*surveillance_fixture(missing=True))
        self.assertTrue(all("MISSINGNESS_LIMIT" in p.alerts for p in report.points))
        self.assertTrue(all(p.mixture_wealth.numerator < p.mixture_wealth.denominator
                            for p in report.points))
        self.assertFalse(any("CONDITIONAL_DECAY_E_THRESHOLD" in p.alerts for p in report.points))

    def test_skip_and_tampered_session_refused(self):
        args = surveillance_fixture()
        with self.assertRaises(ValueError):
            monitor(*args[:4], args[4][1:], *args[5:])
        first = args[4][0]
        changed = replace(first, evidence=replace(first.evidence, source_sha256="c"*64))
        with self.assertRaises(ValueError):
            monitor(*args[:4], (changed, *args[4][1:]), *args[5:])


if __name__ == "__main__":
    unittest.main()


class OfflineEntrypointTests(unittest.TestCase):
    def test_manifest_and_signed_replay(self):
        import json

        from scorpion.apex_wave6_cli import execute
        from scorpion.provenance import canonical_json

        plan, _, fp, segments, rows, policy = native_fixture()
        data = json.loads(canonical_json({"plan": plan, "segments": segments, "records": rows}))
        manifest = execute("native-manifest", data, {})
        self.assertEqual(manifest["authority"], "UNREVIEWED_HASH_ONLY")
        reviewer = key("MARKET_DATA_REVIEWER", "md")
        claim = sign(reviewer, "apex-native-capture-review", 300, manifest["scope_sha256"])
        data.update(json.loads(canonical_json({"claim": claim, "frontier_policy": fp,
                                               "native_policy": policy})))
        result = execute("native", data, {reviewer[1].key_id: reviewer[1]})
        self.assertEqual(result["replay"], replay_native(
            plan, admit_native(plan.contracts, segments, rows, claim, reviewer[1]), fp, policy))
        data["unexpected"] = True
        with self.assertRaises(ValueError):
            execute("native", data, {reviewer[1].key_id: reviewer[1]})
