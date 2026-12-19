"""Append-only account-scoped PAPER loss memory and quarantine diagnostics.

The sealed roster and independently retained head prevent silent truncation
within this roster. They do not prove completeness of an external account.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields
from pathlib import Path

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_loss_recovery import Episode, Report, episodes, summarize
from .apex_paper_lifecycle import GENESIS, Audit, Campaign, _connect
from .apex_provider_reconcile import Snapshot, compare
from .provenance import canonical_json, stable_hash

REGIMES = ("TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOLATILITY", "UNKNOWN")


@dataclass(frozen=True, slots=True)
class Policy:
    account: str
    venue: str
    campaign_sha256s: tuple[str, ...]
    account_reviewer: str
    paper_observer: str
    context_observer: str
    gross_loss_limit_cents: int
    drawdown_limit_cents: int
    quarantine_loss_count: int
    max_snapshot_age_ms: int
    base_stress_cents: int
    base_micro: int
    reduction_bps_by_loss: tuple[int, ...]

    def __post_init__(self) -> None:
        for i in (self.account, self.venue, self.account_reviewer, self.paper_observer,
                  self.context_observer):
            identifier(i)
        if (not 2 <= len(self.campaign_sha256s) <= 32
                or len(set(self.campaign_sha256s)) != len(self.campaign_sha256s)):
            raise ValueError("account roster")
        for h in self.campaign_sha256s:
            digest(h)
        integer(self.gross_loss_limit_cents, 1, 10**12)
        integer(self.drawdown_limit_cents, 1, 10**12)
        integer(self.quarantine_loss_count, 1, 4096)
        integer(self.max_snapshot_age_ms, 1, 60_000)
        integer(self.base_stress_cents, 1, 10**12)
        integer(self.base_micro, 1, 10000)
        schedule = self.reduction_bps_by_loss
        if (not 2 <= len(schedule) <= 32 or schedule[0] != 10000 or schedule[-1] != 0
                or schedule[1] >= 10000
                or any(type(x) is not int or not 0 <= x <= 10000 for x in schedule)
                or any(a < b for a, b in zip(schedule, schedule[1:], strict=False))):
            raise ValueError("nonincreasing account risk schedule")


@dataclass(frozen=True, slots=True)
class Context:
    intent: str
    intent_sha256: str
    regime: str

    def __post_init__(self) -> None:
        identifier(self.intent)
        digest(self.intent_sha256)
        if self.regime not in REGIMES:
            raise ValueError("context regime")


@dataclass(frozen=True, slots=True)
class Row:
    episode: Episode
    strategy_sha256: str
    seal_sha256: str
    side: int
    decision_ms: int
    regime: str


@dataclass(frozen=True, slots=True)
class Record:
    policy_sha256: str
    ordinal: int
    prior_sha256: str
    campaign_sha256: str
    starts_ms: int
    expires_ms: int
    observed_ms: int
    audit_sha256: str
    comparison_sha256: str
    context_sha256: str
    signals: tuple[str, ...]
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class Entry:
    record: Record
    account_claim: Claim
    observer_claim: Claim


@dataclass(frozen=True, slots=True)
class Memory:
    policy_sha256: str
    head_sha256: str
    head_signed_ms: int
    records: tuple[Record, ...]
    gross_loss_cents: int
    net_closed_cents: int
    maximum_grouped_drawdown_cents: int
    quarantined_strategies: tuple[str, ...]
    report_sha256: str
    authority: str = "SEALED_PAPER_ACCOUNT_MEMORY_ONLY"
    verifies_external_account_completeness: bool = False
    authorizes_orders: bool = False


def binding(p: Policy, seal: Claim, keys: dict[str, TrustKey]) -> str:
    cu, ar, ob, co = (keys[k] for k in
                      (seal.key_id, p.account_reviewer, p.paper_observer, p.context_observer))
    distinct_keys(cu, ar, ob, co)
    if (ar.role, ob.role, co.role) != ("ACCOUNT_REVIEWER", "PAPER_OBSERVER", "SOURCE_OBSERVER"):
        raise ValueError("memory role scope")
    pin = stable_hash(p)
    verify(seal, cu, "apex-loss-memory-policy", "CUSTODIAN", pin)
    return stable_hash((p, seal, cu, ar, ob, co))


def enrich(c: Campaign, p: Policy, a: Audit, contexts: tuple[tuple[Context, Claim], ...],
           keys: dict[str, TrustKey]) -> tuple[Row, ...]:
    im = {i.identity: i for i in c.intents}
    seen: dict[str, str] = {}
    if len(contexts) > len(im):
        raise ValueError("context roster")
    for ctx, proof in contexts:
        i = im.get(ctx.intent)
        if (i is None or ctx.intent in seen or ctx.intent_sha256 != stable_hash(i)
                or not c.starts_ms <= proof.signed_ms <= i.created_ms):
            raise ValueError("context scope or chronology")
        verify(proof, keys[p.context_observer], "apex-loss-memory-context", "SOURCE_OBSERVER",
               stable_hash((stable_hash(p), stable_hash(c), ctx)))
        seen[ctx.intent] = ctx.regime
    rows, opened = episodes(c, a)
    if opened:
        raise ValueError("unclosed flat-to-flat episodes")
    return tuple(Row(r, c.strategy_sha256, c.seal_sha256, im[r.intent].side,
                     im[r.intent].created_ms, seen.get(r.intent, "UNKNOWN")) for r in rows)


def prepare(p: Policy, seal: Claim, c: Campaign, a: Audit, snapshot: Snapshot,
            snapshot_claim: Claim, audit_claim: Claim,
            contexts: tuple[tuple[Context, Claim], ...], memory: Memory,
            keys: dict[str, TrustKey], now_ms: int) -> Record:
    binding(p, seal, keys)
    n = len(memory.records)
    pin = stable_hash(p)
    if (memory.policy_sha256 != pin or n >= len(p.campaign_sha256s)
            or stable_hash(c) != p.campaign_sha256s[n]
            or (c.account, c.venue) != (p.account, p.venue)
            or not seal.signed_ms < c.starts_ms
            or (memory.records and memory.head_signed_ms >= c.starts_ms)
            or not c.expires_ms <= snapshot.observed_ms <= snapshot_claim.signed_ms <= now_ms
            or a.open_micro or a.reserved_entry_micro or any(o.working for o in a.orders)
            or snapshot.positions or snapshot.working):
        raise ValueError("closed campaign roster, chronology or flatness")
    comp = compare(c, a, snapshot, snapshot_claim, keys[p.paper_observer],
                   audit_claim, keys[p.account_reviewer], snapshot_claim.signed_ms,
                   p.max_snapshot_age_ms)
    if comp.blockers or comp.status != "DECLARED_SNAPSHOT_RECONCILED":
        raise ValueError("unreconciled closed campaign")
    rows = enrich(c, p, a, contexts, keys)
    signals = tuple(sorted({i.signal for i in c.intents}))
    if set(signals) & {s for r in memory.records for s in r.signals}:
        raise ValueError("reused cross-campaign signal")
    return Record(pin, n+1, memory.head_sha256, stable_hash(c), c.starts_ms, c.expires_ms,
                  snapshot_claim.signed_ms, a.report_sha256, comp.report_sha256,
                  stable_hash(contexts), signals, rows)


def _entry(raw: str) -> Entry:
    data = json.loads(raw)
    rec = data["record"]
    rec["signals"] = tuple(rec["signals"])
    rec["rows"] = tuple(Row(**dict(r, episode=Episode(**r["episode"]))) for r in rec["rows"])
    return Entry(Record(**rec), Claim(**data["account_claim"]), Claim(**data["observer_claim"]))


def _material(p: Policy, seal: Claim, entries: tuple[Entry, ...],
              keys: dict[str, TrustKey], expected_head: str) -> Memory:
    digest(expected_head)
    pin = stable_hash(p)
    head = GENESIS
    end = seal.signed_ms
    signals: set[str] = set()
    fill_ids: set[str] = set()
    records = []
    counts: dict[str, int] = {}
    if len(entries) > len(p.campaign_sha256s):
        raise ValueError("archive length")
    for n, e in enumerate(entries, 1):
        r = e.record
        if (r.policy_sha256 != pin or r.ordinal != n or r.prior_sha256 != head
                or r.campaign_sha256 != p.campaign_sha256s[n-1]
                or not end < r.starts_ms < r.expires_ms <= r.observed_ms
                <= e.account_claim.signed_ms <= e.observer_claim.signed_ms
                or r.signals != tuple(sorted(set(r.signals))) or signals & set(r.signals)):
            raise ValueError("archive roster, predecessor or chronology")
        verify(e.account_claim, keys[p.account_reviewer], "apex-loss-memory-record-account",
               "ACCOUNT_REVIEWER", stable_hash(r))
        verify(e.observer_claim, keys[p.paper_observer], "apex-loss-memory-record-observer",
               "PAPER_OBSERVER", stable_hash((r, e.account_claim)))
        if len(r.rows) > 4096:
            raise ValueError("archive episode bound")
        for row in r.rows:
            ep = row.episode
            if (ep.signal not in r.signals or not r.starts_ms <= row.decision_ms
                    <= ep.closed_observed_ms <= r.observed_ms
                    or ep.first_fill_id == ep.last_fill_id or ep.first_fill_id in fill_ids
                    or ep.last_fill_id in fill_ids):
                raise ValueError("archive episode binding or repeated fill")
            fill_ids.update((ep.first_fill_id, ep.last_fill_id))
            if ep.net_cents < 0:
                counts[row.strategy_sha256] = counts.get(row.strategy_sha256, 0)+1
        signals.update(r.signals)
        head = stable_hash(e)
        end = e.observer_claim.signed_ms
        records.append(r)
    if head != expected_head:
        raise ValueError("retained archive head mismatch")
    all_rows = tuple(sorted((r.episode for entry in records for r in entry.rows),
                            key=lambda e: (e.closed_observed_ms, e.first_fill_id)))
    gross, net, _, dd, _, _ = summarize(all_rows)
    values = (pin, head, end, tuple(records), gross, net, dd,
              tuple(sorted(k for k, v in counts.items() if v >= p.quarantine_loss_count)))
    return Memory(*values, stable_hash(("apex-loss-account-memory-v1", values)))


def initialize(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey]) -> None:
    pin = binding(p, seal, keys)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE header(binding TEXT NOT NULL)")
        db.execute("INSERT INTO header VALUES (?)", (pin,))
        db.execute("CREATE TABLE records(ordinal INTEGER PRIMARY KEY, entry TEXT NOT NULL)")
        db.execute("COMMIT")
    finally:
        db.close()


def read(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
         expected_head: str) -> Memory:
    pin = binding(p, seal, keys)
    if not path.is_file():
        raise ValueError("archive must exist")
    db = _connect(path)
    try:
        db.execute("BEGIN")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("archive binding")
        entries = tuple(_entry(row[0]) for row in db.execute(
            "SELECT entry FROM records ORDER BY ordinal").fetchall())
        return _material(p, seal, entries, keys, expected_head)
    finally:
        db.close()


@contextmanager
def locked_read(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
                expected_head: str) -> Iterator[Memory]:
    """Lock the archive before reading and through the journal commit."""
    pin = binding(p, seal, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("archive binding")
        rows = db.execute("SELECT entry FROM records ORDER BY ordinal LIMIT 33").fetchall()
        if len(rows) > 32:
            raise ValueError("archive length")
        entries = tuple(_entry(row[0]) for row in rows)
        yield _material(p, seal, entries, keys, expected_head)
    finally:
        # It is deliberately read-only; rollback releases the write reservation.
        db.close()


def append(path: Path, p: Policy, seal: Claim, keys: dict[str, TrustKey],
           expected_head: str, record: Record, account_claim: Claim,
           observer_claim: Claim) -> Memory:
    """Internal helper; the CLI independently prepares the record from journal evidence."""
    pin = binding(p, seal, keys)
    if not path.is_file():
        raise ValueError("archive must exist")
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT binding FROM header").fetchall() != [(pin,)]:
            raise ValueError("archive binding")
        entries = tuple(_entry(row[0]) for row in db.execute(
            "SELECT entry FROM records ORDER BY ordinal").fetchall())
        _material(p, seal, entries, keys, expected_head)
        entry = Entry(record, account_claim, observer_claim)
        result = _material(p, seal, (*entries, entry), keys, stable_hash(entry))
        db.execute("INSERT INTO records VALUES (?, ?)", (record.ordinal, canonical_json(entry)))
        db.execute("COMMIT")
        return result
    finally:
        db.close()


@dataclass(frozen=True, slots=True)
class Guard:
    memory_sha256: str
    recovery_sha256: str
    campaign_sha256: str
    gross_loss_cents: int
    maximum_grouped_drawdown_cents: int
    strategy_loss_count: int
    remaining_stress_cents: int
    micro_ceiling: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "ACCOUNT_ROSTER_PAPER_VETO_ONLY"
    authorizes_orders: bool = False


def guard(p: Policy, memory: Memory, current: Campaign, recovery: Report) -> Guard:
    n = len(memory.records)
    report_fields = tuple(getattr(recovery, f.name) for f in fields(recovery)
                          if f.name not in {"report_sha256", "authority", "authorizes_orders",
                                            "authorizes_live_activation",
                                            "establishes_intraday_loss_bound"})
    if (recovery.report_sha256 != stable_hash(("apex-post-loss-review-v1", report_fields))
            or recovery.authority != "POST_LOSS_SUPERVISED_PAPER_REVIEW_ONLY"
            or recovery.authorizes_orders or recovery.authorizes_live_activation
            or recovery.establishes_intraday_loss_bound):
        raise ValueError("recovery report integrity")
    if (memory.policy_sha256 != stable_hash(p) or n >= len(p.campaign_sha256s)
            or p.campaign_sha256s[n] != stable_hash(current)
            or recovery.campaign_sha256 != stable_hash(current)
            or (current.account, current.venue) != (p.account, p.venue)
            or (memory.records and memory.head_signed_ms >= current.starts_ms)
            or {i.signal for i in current.intents} & {s for r in memory.records for s in r.signals}
            or not current.starts_ms <= recovery.evaluated_ms < current.expires_ms):
        raise ValueError("current campaign outside account roster")
    past = tuple(r for rec in memory.records for r in rec.rows)
    rows = tuple(sorted((*[r.episode for r in past], *recovery.episodes),
                        key=lambda e: (e.closed_observed_ms, e.first_fill_id)))
    gross, _, _, dd, _, _ = summarize(rows)
    if recovery.loss_count != sum(e.net_cents < 0 for e in recovery.episodes):
        raise ValueError("recovery loss count")
    if {f for r in past for f in (r.episode.first_fill_id, r.episode.last_fill_id)} & {
        f for e in recovery.episodes for f in (e.first_fill_id, e.last_fill_id)
    }:
        raise ValueError("cross-campaign repeated fill")
    count = sum(r.episode.net_cents < 0 and r.strategy_sha256 == current.strategy_sha256
                for r in past)+recovery.loss_count
    total_losses = sum(e.net_cents < 0 for e in rows)
    bps = p.reduction_bps_by_loss[min(total_losses, len(p.reduction_bps_by_loss)-1)]
    remaining = max(0, min(p.gross_loss_limit_cents-gross, p.drawdown_limit_cents-dd,
                           recovery.stress_ceiling_cents, p.base_stress_cents*bps//10000))
    micro = min(recovery.micro_ceiling, p.base_micro*bps//10000)
    blockers = set(recovery.blockers)
    if count >= p.quarantine_loss_count:
        blockers.add("STRATEGY_LOSS_QUARANTINE")
    if remaining < recovery.proposed_worst_stress_cents or remaining == 0:
        blockers.add("ACCOUNT_ROSTER_LOSS_BUDGET")
    if micro == 0 or recovery.proposed_micro > micro:
        blockers.add("ACCOUNT_ROSTER_MICRO_CEILING")
    result = (memory.report_sha256, recovery.report_sha256, stable_hash(current),
              gross, dd, count, remaining, micro, tuple(sorted(blockers)))
    return Guard(*result, stable_hash(("apex-loss-account-guard-v1", result)))
