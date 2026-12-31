"""Pure access qualification: pin an official bot and enforce least privilege."""
from __future__ import annotations

from dataclasses import dataclass


def bot_id(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or not 1 <= len(value) <= 20:
        raise ValueError("explicit official bot user ID required")
    identity = int(value)
    if not 0 < identity < 2 ** 64:
        raise ValueError("invalid official bot user ID")
    return identity


@dataclass(frozen=True, slots=True)
class AccessObservation:
    principal_id: int | None
    is_bot: bool
    guild_present: bool
    channel_present: bool
    can_view: bool
    administrative: bool
    can_mutate_channel: bool
    message_content_requested: bool


def qualify_access(expected_bot_id: int, observation: AccessObservation) -> str:
    """No authorizing action; evaluate capability already granted by Discord."""
    if observation.principal_id != expected_bot_id or not observation.is_bot:
        return "BOT_IDENTITY_MISMATCH"
    if not observation.guild_present or not observation.channel_present:
        return "CHANNEL_NOT_GRANTED"
    if not observation.can_view:
        return "VIEW_NOT_GRANTED"
    if observation.administrative or observation.can_mutate_channel:
        return "EXCESS_PRIVILEGE"
    if not observation.message_content_requested:
        return "CONTENT_INTENT_MISSING"
    return "SCOPE_OBSERVED"
