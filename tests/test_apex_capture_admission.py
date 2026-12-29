from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from scorpion.apex_capture_admission import CaptureStream, Frame, admit_capture
from scorpion.apex_futures import Contract, Plan, Signal
from scorpion.apex_futures_cli import _load


def fixture() -> tuple[Plan, tuple[CaptureStream, ...], tuple[Frame, ...]]:
    contracts = (Contract("NQ", "NQH2027", 1, 10000, 200),
                 Contract("MNQ", "MNQH2027", 1, 10000, 50))
    plan = Plan((Signal("call-1", "QQQ", 1, "DIRECTIONAL", 100, 110),),
                contracts, (0,), (0,), 50, 20, 10, 20, 30, 5, 4)
    streams = tuple(CaptureStream(c.root, c.symbol, 10, 17, 90_000_000, 190_000_000)
                    for c in contracts)
    frames = tuple(Frame(c.root, seq, t*1_000_000+1, t*1_000_000+999_999,
                         "QUOTE", 1000+seq, 1001+seq, 30, 30)
                   for c in contracts for seq, t in enumerate(
                       (95, 105, 115, 125, 135, 145, 155, 165), 10))
    return plan, streams, frames


class CaptureAdmissionTests(unittest.TestCase):
    def test_exact_rounding_and_reproducibility(self) -> None:
        p, s, f = fixture()
        a = admit_capture(p, s, f)
        self.assertEqual(a, admit_capture(p, s, f))
        self.assertFalse(a.verifies_provider_identity)
        assert a.quotes is not None
        self.assertEqual(len(a.quotes), 16)
        self.assertEqual((a.quotes[0].event_ms, a.quotes[0].received_ms), (95, 96))
        self.assertTrue(all(not audit.blockers for audit in a.audit))

    def test_missing_sequence_and_duplicate(self) -> None:
        p, s, f = fixture()
        for frames in (f[:1]+f[2:], (f[0], *f)):
            a = admit_capture(p, s, frames)
            self.assertIsNone(a.quotes)
            self.assertIn("NONCONTIGUOUS_SEQUENCE", a.audit[0].blockers)
            self.assertIn("FRAME_COUNT_MISMATCH", a.audit[0].blockers)

    def test_withdrawal_and_gap_never_silently_removed(self) -> None:
        p, s, f = fixture()
        for kind in ("WITHDRAW", "GAP"):
            row = Frame(f[2].stream, f[2].sequence, f[2].event_ns, f[2].received_ns, kind)
            report = admit_capture(p, s, (*f[:2], row, *f[3:]))
            self.assertIsNone(report.quotes)
            self.assertIn("EXPLICIT_"+kind, report.audit[0].blockers)

    def test_millisecond_collision_rejected(self) -> None:
        p, s, f = fixture()
        collision = replace(f[1], event_ns=f[0].event_ns+1,
                            received_ns=f[0].received_ns+1)
        report = admit_capture(p, s, (f[0], collision, *f[2:]))
        self.assertIsNone(report.quotes)
        self.assertIn("MILLISECOND_COLLISION", report.audit[0].blockers)

    def test_unknown_stream_and_bad_shape(self) -> None:
        p, s, f = fixture()
        with self.assertRaises(ValueError):
            admit_capture(p, s, (replace(f[0], stream="bad"), *f[1:]))
        with self.assertRaises(ValueError):
            replace(f[0], kind="HEARTBEAT")
        with self.assertRaises(ValueError):
            admit_capture(p, s[:1], f)

    def test_cli_reports_blocked_capture_and_no_replay(self) -> None:
        p, s, f = fixture()
        with tempfile.TemporaryDirectory() as d:
            plan_file, tape_file = Path(d)/"plan", Path(d)/"tape"
            plan_file.write_text(json.dumps(dict(asdict(p), schema="scorpion.apex-plan.v1",
                                                 authority="RESEARCH_ONLY")))
            tape_file.write_text(json.dumps({"schema": "scorpion.apex-capture.v1",
                                             "authority": "RESEARCH_ONLY",
                                             "streams": [asdict(v) for v in s],
                                             "frames": [asdict(v) for v in f[1:]]}))
            pp = hashlib.sha256(plan_file.read_bytes()).hexdigest()
            tp = hashlib.sha256(tape_file.read_bytes()).hexdigest()
            result = json.loads(_load(plan_file, pp, tape_file, tp))
            self.assertIsNone(result["report"])
            self.assertIsNone(result["capture_admission"]["quotes"])
            self.assertTrue(result["capture_admission"]["audit"][0]["blockers"])


if __name__ == "__main__":
    unittest.main()
