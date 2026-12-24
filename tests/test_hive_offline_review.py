import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scorpion.hive_offline_review import canonical, review


def pin(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fixture(count: int = 2) -> tuple[bytes, bytes]:
    intents = [{"order_id": f"test-{i}", "quantity": 5} for i in range(count)]
    events = []
    observations = []
    for i in range(count):
        key = f"test-{i}"
        for action, quantity in (("ACCEPT", 0), ("FILL", 5)):
            seq = len(events) + 1
            events.append({
                "sequence": seq, "event_id": f"evt-{seq}", "order_id": key,
                "action": action, "quantity": quantity,
            })
        observations.append({"order_id": key, "state": "FILLED", "filled": 5})
    return (
        json.dumps({"schema": "synthetic-transcript-v1", "intents": intents,
                    "events": events}).encode(),
        json.dumps({"schema": "synthetic-snapshot-v1", "observations": observations}).encode(),
    )


class TestOfflineReview(TestCase):
    def test_variable_roster_and_determinism(self) -> None:
        for count in (1, 17, 1024):
            source, snapshot = fixture(count)
            report = review(source, pin(source), snapshot, pin(snapshot))
            self.assertEqual(report["intent_count"], count)
            self.assertEqual(report["event_count"], count * 2)
            self.assertEqual(report["external_readiness"], "NOT_TESTED")
            self.assertEqual(report, review(source, pin(source), snapshot, pin(snapshot)))
            self.assertIn(b'"disposition":"MATCHED_SYNTHETIC"', canonical(report))

    def test_separate_snapshot_disagrees(self) -> None:
        source, snapshot = fixture()
        altered = json.loads(snapshot)
        altered["observations"][0]["filled"] = 4
        mismatch = json.dumps(altered).encode()
        result = canonical(review(source, pin(source), mismatch, pin(mismatch)))
        self.assertIn(b'"reason":"SNAPSHOT_STATE_MISMATCH"', result)
        self.assertIn(b'"disposition":"BLOCKED"', result)

    def test_pin_mismatch_and_duplicate_keys(self) -> None:
        source, snapshot = fixture()
        with self.assertRaises(ValueError):
            review(source + b" ", pin(source), snapshot, pin(snapshot))
        duplicate = source.replace(b'"schema":', b'"schema": "false", "schema":')
        with self.assertRaises(ValueError):
            review(duplicate, pin(duplicate), snapshot, pin(snapshot))

    def test_schema_extra_fields_and_bool_refused(self) -> None:
        source, snapshot = fixture()
        for change in ("schema", "extra", "bool"):
            altered = json.loads(source)
            if change == "schema":
                altered["schema"] = "external"
            elif change == "extra":
                altered["events"][0]["unexpected"] = 1
            else:
                altered["intents"][0]["quantity"] = True
            data = json.dumps(altered).encode()
            with self.assertRaises(ValueError):
                review(data, pin(data), snapshot, pin(snapshot))

    def test_real_cli_replays_saved_artifact_and_refuses_mutation(self) -> None:
        source, snapshot = fixture()
        with TemporaryDirectory() as folder:
            base = Path(folder)
            transcript_path, snapshot_path = base / "source.json", base / "snapshot.json"
            report_path = base / "report.json"
            transcript_path.write_bytes(source)
            snapshot_path.write_bytes(snapshot)
            args = [
                sys.executable, "-m", "scorpion.hive_offline_review",
                "--transcript", str(transcript_path), "--transcript-sha256", pin(source),
                "--snapshot", str(snapshot_path), "--snapshot-sha256", pin(snapshot),
            ]
            env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
            first = subprocess.run(args, capture_output=True, check=True, env=env, timeout=10)
            report_path.write_bytes(first.stdout)
            replay_args = [*args, "--verify-report", str(report_path)]
            second = subprocess.run(
                replay_args, capture_output=True, check=True, env=env, timeout=10,
            )
            self.assertEqual(first.stdout, second.stdout)
            report_path.write_bytes(first.stdout.replace(b"MATCHED_SYNTHETIC", b"ALTERED"))
            result = subprocess.run(
                replay_args, capture_output=True, check=False, env=env, timeout=10,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b"")

    def test_real_cli_blocked_returns_one(self) -> None:
        source, snapshot = fixture()
        altered = json.loads(snapshot)
        altered["observations"] = []
        mismatch = json.dumps(altered).encode()
        with TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "source").write_bytes(source)
            (base / "snapshot").write_bytes(mismatch)
            args = [
                sys.executable, "-m", "scorpion.hive_offline_review",
                "--transcript", str(base / "source"), "--transcript-sha256", pin(source),
                "--snapshot", str(base / "snapshot"), "--snapshot-sha256", pin(mismatch),
            ]
            result = subprocess.run(
                args, capture_output=True, check=False, timeout=10,
                env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"SNAPSHOT_ROSTER_MISMATCH", result.stdout)
