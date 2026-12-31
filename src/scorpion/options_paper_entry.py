"""Deterministic supervised entry proposal bridge; never submits orders."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from .config import MARKET_TZ
from .domain import SignalEvent
from .options_king_campaign import Budget, Stage, entry_eligible
from .options_paper_ledger import Intent, OptionPaperLedger, validate_symbol
from .options_paper_probe import AccountEvidence, VerifiedContract


@dataclass(frozen=True, slots=True)
class EntryQuote:
    symbol: str
    observed_at: datetime
    ask_cents: int

    def __post_init__(self) -> None:
        validate_symbol(self.symbol)
        if self.observed_at.utcoffset() is None or type(self.ask_cents) is not int:
            raise ValueError("aware quote timestamp and integer cents required")
        if not 0 < self.ask_cents <= 100_000:
            raise ValueError("quote premium out of bounds")


def prepare_entry(
    event: SignalEvent,
    allowed_authors: frozenset[str],
    contract: VerifiedContract,
    account: AccountEvidence,
    quote: EntryQuote,
    ledger: OptionPaperLedger,
    *,
    now: datetime,
    max_signal_age: timedelta,
    max_quote_age: timedelta,
    max_fee_cents_per_contract: int,
) -> str | None:
    """Bind verified metadata to an entry event and reserve a review-only intent.

    The caller must independently obtain fresh account/contract evidence and quotes;
    this bridge does not authenticate arbitrary constructed evidence objects.
    """
    if not entry_eligible(event, allowed_authors):
        return None
    if (
        now.utcoffset() is None
        or not timedelta(0) < max_signal_age <= timedelta(minutes=5)
        or not timedelta(0) < max_quote_age <= timedelta(seconds=10)
        or type(max_fee_cents_per_contract) is not int
        or max_fee_cents_per_contract < 0
        or not timedelta(0) <= now - event.received_ts_utc <= max_signal_age
        or not timedelta(0) <= now - quote.observed_at <= max_quote_age
        or quote.observed_at < event.received_ts_utc
    ):
        return None
    if (
        account.account_id != ledger.account
        or event.ticker != contract.underlying
        or event.expiry != contract.expiry
        or event.expiry <= now.astimezone(MARKET_TZ).date()
        or event.option_side is None
        or event.option_side.lower() != contract.side
        or event.strike != contract.strike
        or quote.symbol != contract.symbol
    ):
        return None
    equity_cents = int(account.equity * 100)
    budget = Budget(Decimal(equity_cents) / 100)
    quantity = budget.contracts(
        Stage.ENTRY, Decimal(quote.ask_cents) / 100, Decimal(0), Decimal(0),
        Decimal(max_fee_cents_per_contract) / 100, account.buying_power,
    )
    if quantity <= 0:
        return None
    # Original message ID, not edit revision, is the call generation anchor.
    # A changed edit cannot create a second ENTRY stage.
    call_id = "entry-" + event.message_id
    ledger.register_call(call_id, contract.symbol, equity_cents)
    return ledger.prepare(Intent(
        call_id, event.event_id, "ENTRY", quantity, quote.ask_cents, max_fee_cents_per_contract,
    ))
