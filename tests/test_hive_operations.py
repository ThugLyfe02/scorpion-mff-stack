import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest import TestCase

from scorpion.hive_canary import percentile_ns, run_canary
from scorpion.hive_operations import IncidentKind, LabTarget, LabTask, diagnose, stage_lab

NOW = datetime(2026, 12, 23, 16, tzinfo=UTC)


def health(phase: str = "CAPTURING", observed: datetime = NOW, accepted: int = 1) -> bytes:
    return json.dumps({
        "phase": phase, "observed": observed.isoformat(), "accepted": accepted,
        "duplicates": 0, "rejected": 0, "authority": "CAPTURE_ONLY", "coverage": "UNPROVEN",
    }).encode()


class TestOperations(TestCase):
    def test_diagnostics_never_authorize(self) -> None:
        rows = (
            (None, IncidentKind.MISSING_HEARTBEAT),
            (b"broken", IncidentKind.MALFORMED_HEARTBEAT),
            (health(observed=NOW + timedelta(seconds=1)), IncidentKind.CLOCK_ANOMALY),
            (health(observed=NOW - timedelta(seconds=30)), IncidentKind.STALE_HEARTBEAT),
            (health("HALTED"), IncidentKind.HALTED),
            (health("RECOVERING"), IncidentKind.RECOVERING),
            (health("STARTING"), IncidentKind.NOT_CAPTURING),
            (health(), IncidentKind.CAPTURE_OBSERVED),
        )
        for raw, expected in rows:
            result = diagnose(raw, NOW)
            self.assertEqual(result.kind, expected)
            self.assertEqual(result.authority, "OBSERVATION_ONLY")
        self.assertEqual(
            diagnose(health(accepted=1), NOW, health(accepted=2)).kind,
            IncidentKind.COUNTER_REGRESSION,
        )

    def test_lab_rejects_unowned_and_privileged_targets(self) -> None:
        target = LabTarget("synthetic", True, True, True, True)
        approved = frozenset({"synthetic"})
        evidence = "a" * 64
        self.assertEqual(stage_lab(
            target, LabTask.SYNTHETIC_CAPTURE, evidence, approved
        ).disposition, "REVIEW_ONLY")
        for invalid in (
            replace(target, owned_synthetic=False),
            replace(target, identity="unapproved"),
            replace(target, network_disabled=False),
            replace(target, production_credentials_absent=False),
            replace(target, broker_access_absent=False),
        ):
            with self.assertRaises(ValueError):
                stage_lab(invalid, LabTask.SYNTHETIC_CAPTURE, evidence, approved)

    def test_actual_synthetic_canary(self) -> None:
        result = run_canary(8)
        self.assertEqual(result["samples"], 8)
        self.assertEqual(result["tamper_detection"], "PASS")
        self.assertEqual(result["scope_filter"], "PASS")
        self.assertEqual(result["provider_connectivity"], "NOT_TESTED")
        self.assertEqual(percentile_ns([5, 3, 1, 4, 2], 0.95), 5)
