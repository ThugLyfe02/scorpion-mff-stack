"""Crash-consistent, signed, non-authoritative research campaign journal.

A campaign is an append-only sequence of independently reviewed artifact
identities. The journal enforces role, order, predecessor, expiry and external
checkpoints. It does not certify an artifact's substantive truth or permit an
order, purchase, deployment or promotion. The database is not an external
notary; an independently retained checkpoint is needed to detect rollback.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, verify
from .apex_futures import identifier, integer
from .provenance import canonical_json, stable_hash

GENESIS = "0"*64
STAGES = (
    ("CREATED", "CUSTODIAN"),
    ("SOURCE_REVIEWED", "SOURCE_REVIEWER"),
    ("ACQUISITION_REVIEWED", "MARKET_DATA_REVIEWER"),
    ("CAPTURE_ADMITTED", "MARKET_DATA_REVIEWER"),
    ("COHORT_SEALED", "CUSTODIAN"),
    ("TRAINING_FROZEN", "RESEARCHER"),
    ("HOLDOUT_RELEASED", "CUSTODIAN"),
    ("HOLDOUT_REVIEWED", "CUSTODIAN"),
    ("PAPER_INTENTS_REVIEWED", "ACCOUNT_REVIEWER"),
    ("PAPER_RECONCILED", "PAPER_OBSERVER"),
    ("HUMAN_REVIEW_PACKET", "CUSTODIAN"),
)
ROLES = dict(STAGES) | {"SUSPENDED": "CUSTODIAN"}


@dataclass(frozen=True, slots=True)
class Transition:
    campaign: str
    sequence: int
    parent_sha256: str
    stage: str
    artifact_sha256: str
    valid_from_ms: int
    expires_ms: int

    def __post_init__(self) -> None:
        identifier(self.campaign)
        integer(self.sequence, 1, len(STAGES)+1)
        digest(self.parent_sha256)
        digest(self.artifact_sha256)
        if self.stage not in ROLES:
            raise ValueError("campaign stage")
        integer(self.valid_from_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.valid_from_ms+1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Entry:
    transition: Transition
    claim: Claim
    entry_sha256: str


@dataclass(frozen=True, slots=True)
class Checkpoint:
    campaign: str
    sequence: int
    head_sha256: str
    trust_sha256: str

    def __post_init__(self) -> None:
        identifier(self.campaign)
        integer(self.sequence, 1, len(STAGES)+1)
        digest(self.head_sha256)
        digest(self.trust_sha256)


@dataclass(frozen=True, slots=True)
class CampaignAudit:
    campaign: str
    trust_sha256: str
    head_sha256: str
    stage: str
    entries: tuple[Entry, ...]
    checkpoint_verified: bool
    report_sha256: str
    authority: str = "RESEARCH_JOURNAL_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def _keys(keys: tuple[TrustKey, ...]) -> dict[str, TrustKey]:
    result = {k.key_id: k for k in keys}
    if (not keys or len(keys) > 64 or len(result) != len(keys)
            or len({k.public_hex for k in keys}) != len(keys)):
        raise ValueError("distinct independently pinned keys required")
    return result


def trust_hash(keys: tuple[TrustKey, ...]) -> str:
    _keys(keys)
    return stable_hash(tuple(sorted(keys, key=lambda k: k.key_id)))


def _connect(path: Path) -> sqlite3.Connection:
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077:
        raise ValueError("journal must be a private regular file")
    c = sqlite3.connect(path, timeout=10, isolation_level=None)
    c.execute("PRAGMA synchronous=FULL")
    c.execute("PRAGMA trusted_schema=OFF")
    c.execute("PRAGMA busy_timeout=10000")
    return c


def create_journal(path: Path, campaign: str, keys: tuple[TrustKey, ...]) -> None:
    identifier(campaign)
    pin = trust_hash(keys)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    c = _connect(path)
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE header(campaign TEXT NOT NULL, trust_hash TEXT NOT NULL)")
        c.execute("INSERT INTO header VALUES (?, ?)", (campaign, pin))
        c.execute("""CREATE TABLE entries(
            seq INTEGER PRIMARY KEY, stage TEXT NOT NULL UNIQUE,
            payload TEXT NOT NULL, claim TEXT NOT NULL, digest TEXT NOT NULL UNIQUE
        )""")
        c.execute("PRAGMA user_version=1")
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def _verify_next(previous: Entry | None, t: Transition, claim: Claim,
                 keys: dict[str, TrustKey], campaign: str) -> Entry:
    if t.campaign != campaign:
        raise ValueError("campaign mismatch")
    sequence = 1 if previous is None else previous.transition.sequence+1
    parent = GENESIS if previous is None else previous.entry_sha256
    if t.sequence != sequence or t.parent_sha256 != parent:
        raise ValueError("campaign predecessor mismatch")
    if previous is not None and previous.transition.stage == "SUSPENDED":
        raise ValueError("suspended campaign is terminal")
    allowed = STAGES[sequence-1][0] if sequence <= len(STAGES) else None
    if t.stage != allowed and not (t.stage == "SUSPENDED" and previous is not None):
        raise ValueError("campaign stage violation")
    if claim.key_id not in keys:
        raise ValueError("unknown campaign key")
    if not t.valid_from_ms <= claim.signed_ms < t.expires_ms:
        raise ValueError("signature outside artifact validity")
    if previous is not None and claim.signed_ms <= previous.claim.signed_ms:
        raise ValueError("nonmonotone claimed time")
    verify(claim, keys[claim.key_id], "apex-campaign-transition", ROLES[t.stage], stable_hash(t))
    return Entry(t, claim, stable_hash(("apex-campaign-entry-v1", t, claim)))


def _read_entries(c: sqlite3.Connection, campaign: str,
                  keys: tuple[TrustKey, ...]) -> tuple[Entry, ...]:
    header = c.execute("SELECT campaign, trust_hash FROM header").fetchall()
    if (header != [(campaign, trust_hash(keys))]
            or c.execute("PRAGMA user_version").fetchone() != (1,)):
        raise ValueError("campaign header/trust mismatch")
    registry = _keys(keys)
    values = c.execute("SELECT seq, stage, payload, claim, digest FROM entries ORDER BY seq "
                       "LIMIT ?", (len(STAGES)+2,)).fetchall()
    if len(values) > len(STAGES)+1:
        raise ValueError("campaign entry bound")
    result: list[Entry] = []
    for seq, stage, payload, raw_claim, stored in values:
        if len(payload) > 4096 or len(raw_claim) > 4096:
            raise ValueError("journal row bound")
        t = Transition(**json.loads(payload))
        claim = Claim(**json.loads(raw_claim))
        entry = _verify_next(result[-1] if result else None, t, claim, registry, campaign)
        if seq != t.sequence or stage != t.stage or stored != entry.entry_sha256:
            raise ValueError("journal stored binding mismatch")
        if payload != canonical_json(t) or raw_claim != canonical_json(claim):
            raise ValueError("noncanonical journal row")
        if any(e.transition.artifact_sha256 == t.artifact_sha256 for e in result):
            raise ValueError("artifact identity reuse")
        result.append(entry)
    return tuple(result)


def _checkpoint(entries: tuple[Entry, ...], keys: tuple[TrustKey, ...], campaign: str,
                checkpoint: Checkpoint | None, claim: Claim | None) -> bool:
    if checkpoint is None and claim is None:
        return False
    if checkpoint is None or claim is None:
        raise ValueError("checkpoint and signature required together")
    registry = _keys(keys)
    if (checkpoint.campaign != campaign or checkpoint.trust_sha256 != trust_hash(keys)
            or checkpoint.sequence > len(entries)
            or entries[checkpoint.sequence-1].entry_sha256 != checkpoint.head_sha256
            or claim.signed_ms < entries[checkpoint.sequence-1].claim.signed_ms
            or claim.key_id not in registry):
        raise ValueError("external checkpoint mismatch or rollback")
    verify(claim, registry[claim.key_id], "apex-campaign-checkpoint", "CUSTODIAN",
           stable_hash(checkpoint))
    return True


def _report(campaign: str, keys: tuple[TrustKey, ...], entries: tuple[Entry, ...],
            checked: bool) -> CampaignAudit:
    head = entries[-1].entry_sha256 if entries else GENESIS
    stage = entries[-1].transition.stage if entries else "EMPTY"
    values = (campaign, trust_hash(keys), head, stage, entries, checked)
    return CampaignAudit(*values, stable_hash(("apex-campaign-audit-v1", values)))


def audit_journal(path: Path, campaign: str, keys: tuple[TrustKey, ...],
                  checkpoint: Checkpoint | None = None,
                  checkpoint_claim: Claim | None = None) -> CampaignAudit:
    c = _connect(path)
    try:
        c.execute("BEGIN")
        entries = _read_entries(c, campaign, keys)
        checked = _checkpoint(entries, keys, campaign, checkpoint, checkpoint_claim)
        c.execute("COMMIT")
        return _report(campaign, keys, entries, checked)
    finally:
        c.close()


def append_transition(path: Path, campaign: str, keys: tuple[TrustKey, ...], transition: Transition,
                      claim: Claim, now_ms: int, checkpoint: Checkpoint | None = None,
                      checkpoint_claim: Claim | None = None) -> CampaignAudit:
    integer(now_ms, 1, MAX_MS)
    c = _connect(path)
    try:
        c.execute("BEGIN IMMEDIATE")
        entries = _read_entries(c, campaign, keys)
        checked = _checkpoint(entries, keys, campaign, checkpoint, checkpoint_claim)
        # Idempotent exact replay only. A different signature or payload on
        # an occupied sequence is a conflict, even when the stage matches.
        if transition.sequence <= len(entries):
            exact = entries[transition.sequence-1]
            if exact.transition != transition or exact.claim != claim:
                raise ValueError("occupied campaign sequence")
            c.execute("COMMIT")
            return _report(campaign, keys, entries, checked)
        if not transition.valid_from_ms <= claim.signed_ms <= now_ms < transition.expires_ms:
            raise ValueError("transition expired or future claim")
        entry = _verify_next(entries[-1] if entries else None, transition, claim, _keys(keys),
                             campaign)
        if any(e.transition.artifact_sha256 == transition.artifact_sha256 for e in entries):
            raise ValueError("artifact identity reuse")
        c.execute("INSERT INTO entries VALUES (?, ?, ?, ?, ?)",
                  (transition.sequence, transition.stage, canonical_json(transition),
                   canonical_json(claim), entry.entry_sha256))
        c.execute("COMMIT")
        return _report(campaign, keys, (*entries, entry), checked)
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()
