"""Narrow futures venue/account contract for read-only live and paper canary use."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Mapping:
    symbol: str
    venue_symbol: str
    contract_id: int
    starts_ms: int
    expires_ms: int

    def __post_init__(self) -> None:
        match = re.fullmatch(r"(MNQ|MES|NQ|ES)([HMUZ])20([2-9][0-9])", self.symbol)
        if match is None:
            raise ValueError("dated Scorpion contract required")
        if self.venue_symbol != match[1]+match[2]+match[3][-1]:
            raise ValueError("venue symbol must match dated contract")
        integer(self.contract_id, 1, 2**63-1)
        integer(self.starts_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.starts_ms+1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Policy:
    environment: str
    local_account: str
    account_id: int
    account_name: str
    campaign_sha256: str
    observer_key: str
    reviewer_key: str
    market_key: str
    starts_ms: int
    expires_ms: int
    max_probe_age_ms: int
    max_probe_span_ms: int
    max_quote_age_ms: int
    max_spread_ticks: int
    max_limit_deviation_ticks: int
    mappings: tuple[Mapping, ...]

    def __post_init__(self) -> None:
        if self.environment not in ("DEMO", "LIVE_READ_ONLY"):
            raise ValueError("no live write environment")
        for v in (self.local_account, self.account_name, self.observer_key,
                  self.reviewer_key, self.market_key):
            identifier(v)
        integer(self.account_id, 1, 2**63-1)
        digest(self.campaign_sha256)
        integer(self.starts_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.starts_ms+1, MAX_MS)
        integer(self.max_probe_age_ms, 1, 60_000)
        integer(self.max_probe_span_ms, 1, 60_000)
        integer(self.max_quote_age_ms, 1, 60_000)
        integer(self.max_spread_ticks, 1, 100)
        integer(self.max_limit_deviation_ticks, 0, 100)
        if (not 1 <= len(self.mappings) <= 16
                or len({m.symbol for m in self.mappings}) != len(self.mappings)
                or len({m.venue_symbol for m in self.mappings}) != len(self.mappings)
                or len({m.contract_id for m in self.mappings}) != len(self.mappings)):
            raise ValueError("duplicate or empty venue mapping")


def binding(p: Policy, seal: Claim, keys: dict[str, TrustKey]) -> str:
    cu, r, o, m = (keys[k] for k in (seal.key_id, p.reviewer_key, p.observer_key, p.market_key))
    distinct_keys(cu, r, o, m)
    if (r.role, o.role, m.role) != ("ACCOUNT_REVIEWER", "PAPER_OBSERVER", "MARKET_DATA_REVIEWER"):
        raise ValueError("venue trust roles")
    if seal.signed_ms >= p.starts_ms:
        raise ValueError("venue policy not presealed")
    verify(seal, cu, "apex-venue-policy", "CUSTODIAN", stable_hash(p))
    return stable_hash((p, seal, cu, r, o, m))


@dataclass(frozen=True, slots=True)
class Read:
    name: str
    start_ms: int
    end_ms: int
    response_sha256: str

    def __post_init__(self) -> None:
        identifier(self.name)
        integer(self.start_ms, 1, MAX_MS)
        integer(self.end_ms, self.start_ms, MAX_MS)
        digest(self.response_sha256)


@dataclass(frozen=True, slots=True)
class Position:
    contract_id: int
    net: int

    def __post_init__(self) -> None:
        integer(self.contract_id, 1, 2**63-1)
        integer(self.net, -10000, 10000)


@dataclass(frozen=True, slots=True)
class Order:
    order_id: int
    contract_id: int
    side: int
    state: str
    client_id: str | None

    def __post_init__(self) -> None:
        integer(self.order_id, 1, 2**63-1)
        integer(self.contract_id, 1, 2**63-1)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("venue order side")
        identifier(self.state)
        if self.client_id is not None:
            identifier(self.client_id)

    @property
    def terminal(self) -> bool:
        return self.state in ("Filled", "Canceled", "Rejected", "Expired")


@dataclass(frozen=True, slots=True)
class Probe:
    policy_sha256: str
    environment: str
    account_id: int
    started_ms: int
    observed_ms: int
    reads: tuple[Read, ...]
    mappings: tuple[Mapping, ...]
    positions: tuple[Position, ...]
    orders: tuple[Order, ...]
    repeat_consistent: bool
    report_sha256: str
    authority: str = "VENUE_READ_OBSERVATION_ONLY"
    establishes_complete_history: bool = False
    authorizes_orders: bool = False


def probe_integrity(p: Policy, probe: Probe) -> None:
    values = (probe.policy_sha256, probe.environment, probe.account_id, probe.started_ms,
              probe.observed_ms, probe.reads, probe.mappings, probe.positions, probe.orders,
              probe.repeat_consistent)
    expected = ("account", *(f"contract-{m.symbol}" for m in p.mappings),
                "positions-a", "orders-a", "positions-b", "orders-b")
    if (probe.report_sha256 != stable_hash(("apex-venue-probe-v1", values))
            or probe.policy_sha256 != stable_hash(p)
            or probe.environment != p.environment or probe.account_id != p.account_id
            or probe.mappings != p.mappings
            or probe.authority != "VENUE_READ_OBSERVATION_ONLY"
            or probe.establishes_complete_history or probe.authorizes_orders
            or tuple(r.name for r in probe.reads) != expected
            or probe.started_ms != probe.reads[0].start_ms
            or probe.observed_ms != probe.reads[-1].end_ms
            or any(a.end_ms > b.start_ms for a, b in zip(probe.reads, probe.reads[1:],
                                                          strict=False))
            or len({x.contract_id for x in probe.positions}) != len(probe.positions)
            or len({x.order_id for x in probe.orders}) != len(probe.orders)):
        raise ValueError("venue observation integrity")


def blockers(p: Policy, probe: Probe, now_ms: int, *, flat: bool) -> tuple[str, ...]:
    probe_integrity(p, probe)
    integer(now_ms, 1, MAX_MS)
    result = set()
    if not p.starts_ms <= probe.started_ms <= probe.observed_ms <= now_ms < p.expires_ms:
        result.add("VENUE_PROBE_OUTSIDE_WINDOW")
    if probe.observed_ms-probe.started_ms > p.max_probe_span_ms:
        result.add("VENUE_PROBE_SPAN")
    if now_ms-probe.observed_ms > p.max_probe_age_ms:
        result.add("VENUE_PROBE_STALE")
    if not probe.repeat_consistent:
        result.add("VENUE_STATE_CHANGED_DURING_PROBE")
    known = {m.contract_id for m in p.mappings}
    if any(x.net and x.contract_id not in known for x in probe.positions):
        result.add("UNMAPPED_OPEN_POSITION")
    if any(not x.terminal and x.contract_id not in known for x in probe.orders):
        result.add("UNMAPPED_WORKING_ORDER")
    if flat and any(x.net for x in probe.positions):
        result.add("VENUE_POSITION_NOT_FLAT")
    if flat and any(not x.terminal for x in probe.orders):
        result.add("VENUE_WORKING_OR_UNKNOWN_ORDER")
    return tuple(sorted(result))
