"""Independently approved native one-micro demo bracket geometry."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_demo_admission import Reservation, Ticket
from .apex_futures import integer
from .apex_venue_types import Policy
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Bracket:
    ticket_sha256: str
    stop_ticks: int
    target_ticks: int
    buffer_cents: int
    stress_budget_cents: int

    def __post_init__(self) -> None:
        digest(self.ticket_sha256)
        integer(self.stop_ticks, 1, 10_000_000)
        integer(self.target_ticks, 1, 10_000_000)
        integer(self.buffer_cents, 1, 10**8)
        integer(self.stress_budget_cents, 1, 10**8)

    def check(self, ticket: Ticket) -> None:
        order = ticket.order
        risk = (order.limit_ticks-self.stop_ticks)*order.side
        reward = (self.target_ticks-order.limit_ticks)*order.side
        tick_cents = 50 if order.venue_symbol.startswith("MNQ") else 125
        if (self.ticket_sha256 != stable_hash(ticket) or risk <= 0 or reward <= 0
                or risk*tick_cents+self.buffer_cents > self.stress_budget_cents):
            raise ValueError("bracket direction, ticket or nominal stress budget")


@dataclass(frozen=True, slots=True)
class ApprovedBracket:
    bracket: Bracket
    claim: Claim

    def validate(self, ticket: Ticket, p: Policy, reviewer: TrustKey, now: int) -> None:
        self.bracket.check(ticket)
        if (p.environment != "DEMO" or reviewer.key_id != p.reviewer_key
                or not ticket.prepared_ms <= self.claim.signed_ms <= now < ticket.expires_ms):
            raise ValueError("bracket approval window")
        verify(self.claim, reviewer, "apex-demo-bracket-permit", "ACCOUNT_REVIEWER",
               stable_hash(self.bracket))

    def check_reservation(self, reservation: Reservation) -> None:
        if self.bracket.stress_budget_cents > reservation.admission.ticket.proposed_stress_cents:
            raise ValueError("bracket exceeds protected reservation")
