"""Options King v1: capture admission and supervised paper proposal boundary.

No broker calls, automatic execution or private Discord access are implemented here.
Separate from the frozen forward shares strategy.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from .config import CHANNELS, GUILD_ID, MARKET_TZ
from .domain import EventKind, RawDiscordMessage, SignalEvent

ZERO = Decimal("0")
ALLOCATION = Decimal("0.02")
STAGE_FRACTIONS = (Decimal("0.30"), Decimal("0.40"), Decimal("0.30"))


class Stage(StrEnum):
    ENTRY = "ENTRY"
    DIP = "DIP"
    REENTRY = "REENTRY"


@dataclass(frozen=True, slots=True)
class CaptureScope:
    """Use only after upstream owner authorization has been independently verified."""

    allowed_authors: frozenset[str]
    max_lag: timedelta

    def admit(self, raw: RawDiscordMessage) -> bool:
        revision = raw.edited_ts_utc or raw.source_ts_utc
        return (
            bool(self.allowed_authors)
            and self.max_lag > timedelta(0)
            and raw.guild_id == GUILD_ID
            and raw.channel_id == CHANNELS["options-king"]
            and raw.author_id in self.allowed_authors
            and bool(raw.message_id and raw.content.strip())
            and raw.source_ts_utc <= revision <= raw.received_ts_utc
            and raw.received_ts_utc - revision <= self.max_lag
        )


def capture_authorized_revision(
    raw: RawDiscordMessage,
    scope: CaptureScope,
    append: Callable[[RawDiscordMessage], bool],
) -> bool:
    """Capture only. Supply the campaign's isolated durable receipt writer.

    The transport must independently authenticate an owner-approved feed;
    channel and author identifiers are filters, not authentication.
    """
    if not scope.admit(raw):
        return False
    return append(raw)


@dataclass(frozen=True, slots=True)
class Budget:
    """Fixed equity snapshot for one call generation, not refreshed at each add."""

    equity: Decimal

    def __post_init__(self) -> None:
        if not self.equity.is_finite() or self.equity <= ZERO:
            raise ValueError("positive finite equity required")

    @property
    def total(self) -> Decimal:
        return self.equity * ALLOCATION

    def stage_cap(self, stage: Stage) -> Decimal:
        index = (Stage.ENTRY, Stage.DIP, Stage.REENTRY).index(stage)
        return self.total * STAGE_FRACTIONS[index]

    def contracts(
        self,
        stage: Stage,
        premium_limit: Decimal,
        stage_reserved: Decimal,
        total_reserved: Decimal,
        fees_per_contract: Decimal,
        buying_power: Decimal,
    ) -> int:
        """Whole long-option contracts only; reservations include working orders."""
        values = (premium_limit, stage_reserved, total_reserved, fees_per_contract, buying_power)
        if any(not v.is_finite() or v < ZERO for v in values) or premium_limit <= ZERO:
            raise ValueError("invalid premium or reservation")
        if stage_reserved > total_reserved:
            raise ValueError("inconsistent reservations")
        remaining = min(
            self.stage_cap(stage) - stage_reserved,
            self.total - total_reserved,
            buying_power,
        )
        cost = premium_limit * 100 + fees_per_contract
        return max(0, int(max(ZERO, remaining) // cost))


def entry_eligible(event: SignalEvent, allowed_authors: frozenset[str]) -> bool:
    """Reject ambiguous, expired, same-day, and non-Options King opening signals."""
    return (
        event.kind == EventKind.ENTRY
        and event.channel_id == CHANNELS["options-king"]
        and event.author_id in allowed_authors
        and event.contract_key is not None
        and event.option_side in ("CALL", "PUT")
        and event.strike is not None
        and event.strike.is_finite()
        and event.strike > ZERO
        and event.expiry is not None
        and event.source_ts_utc.utcoffset() is not None
        and event.received_ts_utc.utcoffset() is not None
        and event.received_ts_utc >= event.source_ts_utc
        and event.expiry > event.received_ts_utc.astimezone(MARKET_TZ).date()
    )


def dip_eligible(initial_fill: Decimal, observed_premium: Decimal) -> bool:
    """The reference is the actual initial fill, never an invented caller price."""
    if any(not v.is_finite() or v <= ZERO for v in (initial_fill, observed_premium)):
        raise ValueError("invalid price")
    return observed_premium <= initial_fill * Decimal("0.85")


def flatten_due(now: datetime, regular_close: datetime, *, swing_confirmed: bool) -> bool:
    """Use a caller-supplied verified exchange calendar close; unknown is intraday."""
    if any(v.tzinfo is None or v.utcoffset() is None for v in (now, regular_close)):
        raise ValueError("aware session times required")
    return not swing_confirmed and now >= regular_close - timedelta(minutes=5)


def trim_quantity(held: int) -> int:
    """Round down, requiring review when an odd/single contract cannot be halved."""
    if type(held) is not int or held < 0:
        raise ValueError("invalid held quantity")
    return held // 2


@dataclass(frozen=True, slots=True)
class FuturesResearchCandidate:
    root: str
    direction: int
    signal_id: str
    authority: str = "RESEARCH_ONLY"


def futures_candidate(
    event: SignalEvent, allowed_authors: frozenset[str], *, directional_confirmed: bool,
) -> FuturesResearchCandidate | None:
    """No sizing or execution authority; dated contract/risk policy resolved downstream."""
    if not directional_confirmed or not entry_eligible(event, allowed_authors):
        return None
    root = {"QQQ": "MNQ", "SPY": "MES"}.get(event.ticker or "")
    if root is None:
        return None
    return FuturesResearchCandidate(
        root, 1 if event.option_side == "CALL" else -1, event.event_id,
    )


def paper_account_admitted(account: dict[str, object], expected_id: str) -> bool:
    """Read-only preflight evidence; caller must use the fixed paper origin."""
    return (
        bool(expected_id)
        and account.get("id") == expected_id
        and account.get("status") == "ACTIVE"
        and account.get("currency") == "USD"
        and account.get("trading_blocked") is False
        and account.get("account_blocked") is False
        and type(account.get("options_trading_level")) is int
        and account.get("options_trading_level") == 3
        and type(account.get("options_approved_level")) is int
        and account.get("options_approved_level") == 3
    )
