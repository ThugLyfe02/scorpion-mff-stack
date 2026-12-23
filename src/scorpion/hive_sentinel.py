"""Persistent official-bot capture. No broker imports, credentials or trade authority."""
from __future__ import annotations

import asyncio
import os
import signal
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self

from .hive_access_policy import bot_id
from .hive_sentinel_state import (
    Health,
    RecoveryBudget,
    assert_clean_launch,
    private_directory,
    receiver_lease,
)
from .options_king_campaign import CaptureScope
from .options_king_receipts import CaptureJournal


class Receiver(Protocol):
    ready_for_capture: bool
    failure_reason: str | None
    failure_gap_recorded: bool
    accepted: int
    duplicates: int
    rejected: int

    async def __aenter__(self) -> Self: ...
    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None,
        tb: TracebackType | None, /,
    ) -> None: ...
    async def start(self, token: str, /, *, reconnect: bool) -> None: ...
    async def close(self) -> None: ...


async def capture_forever(
    directory: Path, stop: asyncio.Event, factory: Callable[[CaptureJournal], Receiver],
) -> None:
    if os.environ.get("SCORPION_OK_AUTHORIZED") != "YES":
        raise ValueError("verified owner-approved bot grant required")
    token = os.environ["SCORPION_OK_DISCORD_BOT_TOKEN"].strip()
    authors = frozenset(os.environ["SCORPION_OK_AUTHOR_IDS"].split(","))
    if not token or not authors or any(not a.isascii() or not a.isdecimal() for a in authors):
        raise ValueError("official bot token and numeric author allowlist required")
    lag = int(os.environ.get("SCORPION_OK_MAX_LAG_SECONDS", "30"))
    if not 1 <= lag <= 300:
        raise ValueError("invalid lag policy")
    scope = CaptureScope(authors, timedelta(seconds=lag))
    approval_ref = os.environ["SCORPION_OK_APPROVAL_REF"]
    budget = RecoveryBudget()
    totals = (0, 0, 0)

    def publish(phase: str, client: Receiver | None = None) -> None:
        counters = totals if client is None else (
            totals[0] + client.accepted, totals[1] + client.duplicates,
            totals[2] + client.rejected,
        )
        Health(phase, datetime.now(UTC), *counters).write(directory)

    try:
        while not stop.is_set():
            publish("STARTING")
            journal = CaptureJournal(directory / "receipts.db", scope, approval_ref)
            client = factory(journal)
            started = time.monotonic()
            connection: asyncio.Task[None] | None = None
            try:
                async with client:
                    connection = asyncio.create_task(client.start(token, reconnect=False))
                    while not connection.done() and not stop.is_set():
                        publish("CAPTURING" if client.ready_for_capture else "STARTING", client)
                        if not client.ready_for_capture and time.monotonic() - started > 45:
                            raise RuntimeError("readiness timed out")
                        with suppress(TimeoutError):
                            await asyncio.wait_for(stop.wait(), timeout=2.0)
                    if stop.is_set():
                        client.ready_for_capture = False
                        await client.close()
                    try:
                        await asyncio.wait_for(connection, timeout=10)
                    except Exception:
                        if client.failure_reason != "disconnect":
                            raise
            except Exception:
                journal.gap("startup_failure")
                raise
            finally:
                if connection is not None and not connection.done():
                    connection.cancel()
                    await asyncio.gather(connection, return_exceptions=True)
            totals = (
                totals[0] + client.accepted, totals[1] + client.duplicates,
                totals[2] + client.rejected,
            )
            if stop.is_set():
                break
            delay = budget.next_delay(
                client.failure_reason or "unexpected_exit", time.monotonic(),
                gap_recorded=client.failure_gap_recorded,
            )
            if delay is None:
                raise RuntimeError("capture requires operator review")
            publish("RECOVERING")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
        publish("STOPPED")
    except Exception:
        publish("HALTED")
        raise RuntimeError("Sentinel halted; operator review required") from None


async def run() -> None:
    from .options_king_receiver import OptionsKingReceiver

    directory = private_directory(Path(os.environ["SCORPION_HIVE_STATE_DIR"]))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    expected = bot_id(os.environ["SCORPION_OK_BOT_ID"])
    with receiver_lease(directory):
        assert_clean_launch(directory)
        await capture_forever(directory, stop, lambda j: OptionsKingReceiver(j, expected))


if __name__ == "__main__":
    # No raw provider exceptions, bot tokens, or configuration values on stderr.
    try:
        asyncio.run(run())
    except Exception:
        raise SystemExit("HIVE Sentinel halted; review configuration and private health") from None
