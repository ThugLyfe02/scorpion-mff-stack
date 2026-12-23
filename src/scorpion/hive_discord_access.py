"""Official Discord Gateway permission observation; never reads message history."""
from __future__ import annotations

import asyncio
import json
import os

import discord

from .config import CHANNELS, GUILD_ID
from .hive_access_policy import AccessObservation, bot_id, qualify_access


def observe(client: discord.Client, expected_bot_id: int) -> str:
    guild = client.get_guild(int(GUILD_ID))
    channel = guild.get_channel(int(CHANNELS["options-king"])) if guild else None
    member = guild.me if guild else None
    valid_channel = isinstance(channel, discord.TextChannel)
    permissions = (
        channel.permissions_for(member)
        if isinstance(channel, discord.TextChannel) and member is not None else None
    )
    mutating = bool(permissions and any((
        permissions.send_messages, permissions.send_messages_in_threads,
        permissions.manage_messages, permissions.manage_channels, permissions.manage_webhooks,
        permissions.manage_threads,
    )))
    return qualify_access(expected_bot_id, AccessObservation(
        principal_id=client.user.id if client.user else None,
        is_bot=bool(client.user and client.user.bot),
        guild_present=guild is not None,
        channel_present=valid_channel,
        can_view=bool(permissions and permissions.view_channel),
        administrative=bool(member and any((
            member.guild_permissions.administrator, member.guild_permissions.manage_guild,
            member.guild_permissions.manage_roles,
        ))),
        can_mutate_channel=mutating,
        message_content_requested=client.intents.message_content,
    ))


class AccessProbe(discord.Client):
    """Connect using an approved official grant, report capabilities, then disconnect."""
    def __init__(self, expected_bot_id: int) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.message_content = True
        super().__init__(intents=intents, max_messages=None)
        self.expected_bot_id = expected_bot_id
        self.result = "READY_NOT_OBSERVED"

    async def on_ready(self) -> None:
        self.result = observe(self, self.expected_bot_id)
        await self.close()


async def probe() -> str:
    if os.environ.get("SCORPION_OK_AUTHORIZED") != "YES":
        return "APPROVAL_NOT_ATTESTED"
    if not os.environ.get("SCORPION_OK_APPROVAL_REF", "").strip():
        return "APPROVAL_REFERENCE_MISSING"
    try:
        identity = bot_id(os.environ["SCORPION_OK_BOT_ID"])
        token = os.environ["SCORPION_OK_DISCORD_BOT_TOKEN"].strip()
        if not token:
            return "BOT_TOKEN_MISSING"
        client = AccessProbe(identity)
        async with client:
            await asyncio.wait_for(client.start(token, reconnect=False), timeout=45)
        return client.result
    except (KeyError, ValueError):
        return "CONFIGURATION_INVALID"
    except Exception:
        return "GATEWAY_NOT_QUALIFIED"


def main() -> None:
    result = asyncio.run(probe())
    print(json.dumps({
        "result": result, "authority": "CAPTURE_ONLY", "coverage": "UNPROVEN",
        "message_content": "NOT_WITNESSED",
    }))
    raise SystemExit(0 if result == "SCOPE_OBSERVED" else 1)


if __name__ == "__main__":
    main()
