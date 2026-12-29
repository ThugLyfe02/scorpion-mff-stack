"""Cryptographically scoped enrollment and single-use paper-shadow entry proof."""
from __future__ import annotations

import json
from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .provenance import canonical_json, stable_hash

PREFIX = "guarded-"


@dataclass(frozen=True, slots=True)
class Enrollment:
    campaign_sha256: str
    account_policy_sha256: str
    archive_binding_sha256: str
    archive_head_sha256: str
    memory_sha256: str
    market_key_id: str
    max_mark_gap_ms: int
    max_mark_age_ms: int
    max_quote_age_ms: int
    max_mark_difference_cents: int
    max_intraday_drawdown_cents: int
    exit_stress_ticks: int

    def __post_init__(self) -> None:
        for h in (self.campaign_sha256, self.account_policy_sha256, self.archive_binding_sha256,
                  self.archive_head_sha256, self.memory_sha256):
            digest(h)
        identifier(self.market_key_id)
        for ms in (self.max_mark_gap_ms, self.max_mark_age_ms, self.max_quote_age_ms):
            integer(ms, 1, 60_000)
        integer(self.max_mark_difference_cents, 0, 10**9)
        integer(self.max_intraday_drawdown_cents, 1, 10**12)
        integer(self.exit_stress_ticks, 0, 1000)


@dataclass(frozen=True, slots=True)
class Enrolled:
    policy: Enrollment
    seal: Claim
    custodian: TrustKey
    market: TrustKey

    def validate(self, campaign_pin: str, starts_ms: int, reviewer: TrustKey,
                 observer: TrustKey) -> None:
        distinct_keys(self.custodian, self.market, reviewer, observer)
        if (self.policy.campaign_sha256 != campaign_pin
                or self.market.key_id != self.policy.market_key_id
                or self.market.role != "MARKET_DATA_REVIEWER"
                or self.seal.signed_ms >= starts_ms):
            raise ValueError("gate enrollment scope")
        verify(self.seal, self.custodian, "apex-entry-gate-enrollment", "CUSTODIAN",
               stable_hash(self.policy))


def parse_enrollment(raw: str) -> Enrolled:
    obj = json.loads(raw)
    result = Enrolled(Enrollment(**obj["policy"]), Claim(**obj["seal"]),
                      TrustKey(**obj["custodian"]), TrustKey(**obj["market"]))
    if canonical_json(result) != raw:
        raise ValueError("enrollment encoding")
    return result


@dataclass(frozen=True, slots=True)
class Ticket:
    enrollment_sha256: str
    memory_sha256: str
    archive_head_sha256: str
    audit_sha256: str
    event_sha256: str
    recovery_sha256: str
    account_guard_sha256: str
    mark_report_sha256: str
    evaluated_ms: int
    expires_ms: int
    permitted_micro: int
    proposed_micro: int
    remaining_stress_cents: int
    proposed_stress_cents: int

    def __post_init__(self) -> None:
        for h in (self.enrollment_sha256, self.memory_sha256, self.archive_head_sha256,
                  self.audit_sha256, self.event_sha256, self.recovery_sha256,
                  self.account_guard_sha256, self.mark_report_sha256):
            digest(h)
        integer(self.evaluated_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.evaluated_ms+1, MAX_MS)
        integer(self.permitted_micro, 1, 10000)
        integer(self.proposed_micro, 1, self.permitted_micro)
        integer(self.remaining_stress_cents, 1, 10**12)
        integer(self.proposed_stress_cents, 1, self.remaining_stress_cents)


@dataclass(frozen=True, slots=True)
class Admission:
    ticket: Ticket
    reviewer_claim: Claim
    observer_claim: Claim

    def validate(self, enrolled: Enrolled, reviewer: TrustKey, observer: TrustKey,
                 audit_sha256: str, event_sha256: str, observed_ms: int,
                 signed_ms: int, proposed_micro: int) -> None:
        t = self.ticket
        p = enrolled.policy
        if (t.enrollment_sha256 != stable_hash(enrolled)
                or t.memory_sha256 != p.memory_sha256
                or t.archive_head_sha256 != p.archive_head_sha256
                or t.audit_sha256 != audit_sha256 or t.event_sha256 != event_sha256
                or t.proposed_micro != proposed_micro
                or not t.evaluated_ms <= self.reviewer_claim.signed_ms
                <= self.observer_claim.signed_ms <= observed_ms <= signed_ms < t.expires_ms):
            raise ValueError("gate ticket scope, exposure or chronology")
        verify(self.reviewer_claim, reviewer, "apex-entry-gate-review", "ACCOUNT_REVIEWER",
               stable_hash(t))
        verify(self.observer_claim, observer, "apex-entry-gate-observer", "PAPER_OBSERVER",
               stable_hash((t, self.reviewer_claim)))


def parse_admission(raw: str) -> Admission:
    obj = json.loads(raw)
    result = Admission(Ticket(**obj["ticket"]), Claim(**obj["reviewer_claim"]),
                       Claim(**obj["observer_claim"]))
    if canonical_json(result) != raw:
        raise ValueError("gate proof encoding")
    return result
