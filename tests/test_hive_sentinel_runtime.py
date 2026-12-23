from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import TracebackType
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from scorpion.hive_sentinel import capture_forever
from scorpion.hive_sentinel_state import RecoveryBudget
from scorpion.options_king_receipts import CaptureJournal

ENV = {
    "SCORPION_OK_AUTHORIZED": "YES",
    "SCORPION_OK_DISCORD_BOT_TOKEN": "synthetic-only",
    "SCORPION_OK_AUTHOR_IDS": "123",
    "SCORPION_OK_APPROVAL_REF": "synthetic",
}


class SyntheticReceiver:
    def __init__(self, journal: CaptureJournal, stop: asyncio.Event, fail: bool) -> None:
        self.journal = journal
        self.stop = stop
        self.fail = fail
        self.ready_for_capture = False
        self.failure_reason: str | None = None
        self.failure_gap_recorded = False
        self.accepted = 0
        self.duplicates = 0
        self.rejected = 0

    async def __aenter__(self) -> SyntheticReceiver:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def start(self, token: str, *, reconnect: bool) -> None:
        if token != "synthetic-only" or reconnect:
            raise AssertionError("unexpected runtime policy")
        if self.fail:
            self.failure_reason = "permission_missing"
            self.journal.gap("permission_missing")
            self.failure_gap_recorded = True
        else:
            self.ready_for_capture = True
            self.stop.set()

    async def close(self) -> None:
        self.ready_for_capture = False


class TestRuntime(IsolatedAsyncioTestCase):
    async def test_graceful_shutdown_and_no_authorization(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder)
            stop = asyncio.Event()
            with (
                patch.dict(os.environ, {"SCORPION_OK_AUTHORIZED": "NO"}, clear=True),
                self.assertRaises(ValueError),
            ):
                await capture_forever(path, stop, lambda j: SyntheticReceiver(j, stop, False))
            self.assertFalse((path / "receipts.db").exists())
            with patch.dict(os.environ, ENV, clear=True):
                await capture_forever(path, stop, lambda j: SyntheticReceiver(j, stop, False))
            health = json.loads((path / "health.json").read_text())
            self.assertEqual(health["phase"], "STOPPED")
            self.assertEqual(health["authority"], "CAPTURE_ONLY")

    async def test_permission_failure_never_retries(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder)
            stop = asyncio.Event()
            calls = 0

            def factory(journal: CaptureJournal) -> SyntheticReceiver:
                nonlocal calls
                calls += 1
                return SyntheticReceiver(journal, stop, True)

            with (
                patch.dict(os.environ, ENV, clear=True),
                self.assertRaisesRegex(RuntimeError, "operator review"),
            ):
                await capture_forever(path, stop, factory)
            self.assertEqual(calls, 1)
            self.assertEqual(json.loads((path / "health.json").read_text())["phase"], "HALTED")


    async def test_known_disconnect_recovers_only_capture(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder)
            stop = asyncio.Event()
            calls = 0

            class Disconnected(SyntheticReceiver):
                async def start(self, token: str, *, reconnect: bool) -> None:
                    self.failure_reason = "disconnect"
                    self.journal.gap("disconnect")
                    self.failure_gap_recorded = True

            def factory(journal: CaptureJournal) -> SyntheticReceiver:
                nonlocal calls
                calls += 1
                if calls == 1:
                    return Disconnected(journal, stop, True)
                return SyntheticReceiver(journal, stop, False)

            # Budget behavior tested separately; accelerate only the delay in this rehearsal.
            original = RecoveryBudget.next_delay

            def no_sleep(
                budget: RecoveryBudget, reason: str, now: float, *, gap_recorded: bool,
            ) -> float | None:
                delay = original(budget, reason, now, gap_recorded=gap_recorded)
                return None if delay is None else 0.0

            with (
                patch.dict(os.environ, ENV, clear=True),
                patch.object(RecoveryBudget, "next_delay", no_sleep),
            ):
                await capture_forever(path, stop, factory)
            self.assertEqual(calls, 2)
            health = json.loads((path / "health.json").read_text())
            self.assertEqual(health["phase"], "STOPPED")
            self.assertEqual(health["coverage"], "UNPROVEN")
