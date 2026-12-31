"""Separate official-bot receiver. No pipeline, broker or execution imports."""
from __future__ import annotations

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path

import discord

from .config import CHANNELS, GUILD_ID
from .domain import RawDiscordMessage
from .hive_access_policy import bot_id
from .hive_discord_access import observe
from .ingest.discord import DiscordSignalClient
from .options_king_campaign import CaptureScope
from .options_king_receipts import CaptureJournal


class OptionsKingReceiver(DiscordSignalClient):
    def __init__(self, journal: CaptureJournal, expected_bot_id: int) -> None:
        super().__init__(self.persist)
        self.journal = journal
        self.expected_bot_id = expected_bot_id
        self._lock = asyncio.Lock()
        self.ready_for_capture = False
        self.failed = False
        self.failure_reason: str | None = None
        self.failure_gap_recorded = False
        self.accepted = 0
        self.rejected = 0
        self.duplicates = 0

    async def persist(self, raw: RawDiscordMessage) -> None:
        async with self._lock:
            if self.failed or not self.ready_for_capture:
                return
            result = await asyncio.to_thread(self.journal.capture, raw)
            if result == "CAPTURED":
                self.accepted += 1
            elif result == "DUPLICATE":
                self.duplicates += 1
            else:
                self.rejected += 1
                await asyncio.to_thread(self.journal.gap, "unmaterialized_signal")

    async def _fail(self, reason: str) -> None:
        if self.failed:
            return
        self.failed = True
        self.failure_reason = reason
        self.ready_for_capture = False
        try:
            async with self._lock:
                await asyncio.to_thread(self.journal.gap, reason)
                self.failure_gap_recorded = True
        finally:
            await self.close()

    async def verify_access(self) -> bool:
        if self.failed or observe(self, self.expected_bot_id) != "SCOPE_OBSERVED":
            await self._fail("permission_missing")
            return False
        return True

    async def on_ready(self) -> None:
        self.ready_for_capture = await self.verify_access()

    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel,
    ) -> None:
        if self.ready_for_capture and str(after.guild.id) == GUILD_ID:
            await self.verify_access()

    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        if self.ready_for_capture and str(after.guild.id) == GUILD_ID:
            await self.verify_access()

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        if self.ready_for_capture and str(guild.id) == GUILD_ID:
            await self._fail("permission_missing")

    async def on_disconnect(self) -> None:
        if self.ready_for_capture:
            await self._fail("disconnect")

    async def _emit(self, message: discord.Message) -> None:
        # Filter before materializing raw evidence. Do not retain other channels.
        if (
            self.ready_for_capture
            and message.guild is not None
            and str(message.guild.id) == GUILD_ID
            and str(message.channel.id) == CHANNELS["options-king"]
            and str(message.author.id) in self.journal.scope.allowed_authors
            and await self.verify_access()
        ):
            await super()._emit(message)

    async def _emit_with_health(self, message: discord.Message) -> None:
        try:
            await super()._emit_with_health(message)
        except Exception:
            await self._fail("callback_failure")

    @staticmethod
    def _scoped(guild_id: int | None, channel_id: int) -> bool:
        return str(guild_id) == GUILD_ID and str(channel_id) == CHANNELS["options-king"]

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if self._scoped(payload.guild_id, payload.channel_id) and payload.cached_message is None:
            # No silent inference or history fetch for an edit with missing provenance.
            await self._fail("uncached_edit")

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if self._scoped(payload.guild_id, payload.channel_id):
            await self._fail("source_delete")

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        if self._scoped(payload.guild_id, payload.channel_id):
            await self._fail("source_delete")


async def run() -> None:
    # Deliberately distinct from generic ingestion and shares-worker env configuration.
    token = os.environ["SCORPION_OK_DISCORD_BOT_TOKEN"].strip()
    authors = frozenset(os.environ["SCORPION_OK_AUTHOR_IDS"].split(","))
    if not token or not authors or any(not a.isascii() or not a.isdecimal() for a in authors):
        raise ValueError("bot token and explicit numeric caller allowlist required")
    if os.environ.get("SCORPION_OK_AUTHORIZED") != "YES":
        raise ValueError("verified administrator authorization required")
    lag = int(os.environ.get("SCORPION_OK_MAX_LAG_SECONDS", "30"))
    if not 1 <= lag <= 300:
        raise ValueError("lag must be between 1 and 300 seconds")
    journal = CaptureJournal(
        Path(os.environ["SCORPION_OK_CAPTURE_DB"]),
        CaptureScope(authors, timedelta(seconds=lag)),
        os.environ["SCORPION_OK_APPROVAL_REF"],
    )
    client = OptionsKingReceiver(journal, bot_id(os.environ["SCORPION_OK_BOT_ID"]))
    try:
        async with client:
            await client.start(token, reconnect=False)
    except Exception:
        journal.gap("startup_failure")
        # Do not log tokens or raw provider responses.
        raise RuntimeError("capture stopped; inspect authorization and connectivity") from None
    finally:
        print(json.dumps(journal.status(), sort_keys=True))
    if client.failed:
        raise RuntimeError("capture halted; independent review required")


if __name__ == "__main__":
    asyncio.run(run())
