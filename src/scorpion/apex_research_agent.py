"""Bounded, deterministic offline futures research worker and review queue.

No arbitrary tool calls, model-generated commands, network, strategy mutation,
broker adapters, or order credentials. A task budget is a declared scheduling
unit, not a CPU-time or cloud-billing guarantee.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_futures_cli import _read
from .apex_wave6_cli import execute as surveillance_execute
from .apex_wave8_cli import execute as native_execute
from .apex_wave10_cli import execute as paper_execute
from .apex_wave11_cli import execute as diagnostic_execute
from .apex_wave14_cli import execute as provenance_execute
from .apex_wave21_cli import execute as calibration_execute
from .apex_wave22_cli import execute as replication_execute
from .apex_wave27_cli import execute as tournament_execute
from .provenance import canonical_json, stable_hash

MODES = ("atlas", "repair", "integrity", "fragility", "overlap", "delay", "redundancy", "regimes",
         "fingerprint", "lag", "factorial", "capacity-frontier", "challenger", "monitor",
         "experiment-ledger", "gap-calibration", "transitions", "forecast-calibration",
         "capture-replication", "opportunity-tournament")
MAX_OUTPUT = 8 << 20
MAX_DB = 128 << 20


@dataclass(frozen=True, slots=True)
class Task:
    identity: str
    mode: str
    input_name: str
    input_sha256: str
    depends: tuple[str, ...]
    uncertainty_units: int
    work_units: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        digest(self.input_sha256)
        path = Path(self.input_name)
        if (self.mode not in MODES or path.name != self.input_name or path.suffix != ".json"
                or self.depends != tuple(sorted(set(self.depends))) or self.identity in self.depends):
            raise ValueError("task scope")
        integer(self.uncertainty_units, 0, 100_000)
        integer(self.work_units, 1, 100_000)


@dataclass(frozen=True, slots=True)
class Campaign:
    identity: str
    tasks: tuple[Task, ...]
    max_units: int
    max_attempts: int
    expires_ms: int
    trust_sha256: str

    def __post_init__(self) -> None:
        identifier(self.identity)
        digest(self.trust_sha256)
        integer(self.max_units, 1, 1_000_000)
        integer(self.max_attempts, 1, 64)
        integer(self.expires_ms, 1, MAX_MS)
        ids = {t.identity for t in self.tasks}
        if (not 1 <= len(self.tasks) <= 64 or len(ids) != len(self.tasks)
                or len({(t.mode, t.input_sha256) for t in self.tasks}) != len(self.tasks)
                or any(not set(t.depends) <= ids for t in self.tasks)):
            raise ValueError("duplicate task, repeated experiment or dependency")
        completed: set[str] = set()
        while len(completed) < len(ids):
            ready = {t.identity for t in self.tasks if set(t.depends) <= completed}-completed
            if not ready:
                raise ValueError("cyclic task graph")
            completed.update(ready)


@dataclass(frozen=True, slots=True)
class Outcome:
    task: str
    state: str
    input_sha256: str
    output_sha256: str | None
    charged_units: int
    started_ms: int | None
    completed_ms: int | None


@dataclass(frozen=True, slots=True)
class Queue:
    campaign_sha256: str
    outcomes: tuple[Outcome, ...]
    consumed_units: int
    attempts: int
    next_task: str | None
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "OFFLINE_AGENT_RESEARCH_ONLY"
    approves_strategy: bool = False
    authorizes_purchase: bool = False
    authorizes_orders: bool = False


def _trust(keys: dict[str, TrustKey]) -> str:
    if (not 1 <= len(keys) <= 64 or any(k != v.key_id for k, v in keys.items())
            or len({v.public_hex for v in keys.values()}) != len(keys)):
        raise ValueError("pinned trust roster")
    return stable_hash(tuple(keys[k] for k in sorted(keys)))


def _binding(c: Campaign, seal: Claim, custodian: TrustKey,
             reviewer: TrustKey, keys: dict[str, TrustKey]) -> str:
    distinct_keys(custodian, reviewer)
    if (reviewer.role != "RESEARCHER" or keys.get(custodian.key_id) != custodian
            or keys.get(reviewer.key_id) != reviewer or c.trust_sha256 != _trust(keys)
            or seal.signed_ms >= c.expires_ms):
        raise ValueError("campaign trust or expiry")
    verify(seal, custodian, "apex-research-agent-seal", "CUSTODIAN", stable_hash(c))
    return stable_hash((c, seal, custodian, reviewer))


def _connect(path: Path) -> sqlite3.Connection:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > MAX_DB:
        raise ValueError("private bounded research journal required")
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA max_page_count=32768")
    return db


def initialize(path: Path, c: Campaign, seal: Claim, custodian: TrustKey,
               reviewer: TrustKey, keys: dict[str, TrustKey]) -> None:
    binding = _binding(c, seal, custodian, reviewer, keys)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE header(binding TEXT NOT NULL)")
        db.execute("INSERT INTO header VALUES (?)", (binding,))
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, state TEXT NOT NULL, start INTEGER,"
                   " finish INTEGER, result TEXT, digest TEXT, claim TEXT)")
        db.executemany("INSERT INTO jobs VALUES (?, 'PENDING', NULL, NULL, NULL, NULL, NULL)",
                       [(t.identity,) for t in c.tasks])
        db.execute("COMMIT")
    finally:
        db.close()


def _result_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def review_material(c: Campaign, task: Task, output_sha256: str, accept: bool) -> str:
    digest(output_sha256)
    if type(accept) is not bool:
        raise ValueError("explicit review decision")
    return stable_hash((stable_hash(c), task, output_sha256, accept))


def _read_state(db: sqlite3.Connection, c: Campaign, binding: str,
                reviewer: TrustKey, now_ms: int) -> Queue:
    if db.execute("SELECT binding FROM header").fetchall() != [(binding,)]:
        raise ValueError("agent journal binding")
    rows = db.execute(
        "SELECT id,state,start,finish,result,digest,claim FROM jobs LIMIT 65"
    ).fetchall()
    by_id = {r[0]: r for r in rows}
    if set(by_id) != {t.identity for t in c.tasks} or len(by_id) != len(rows):
        raise ValueError("job roster mismatch")
    outcomes: list[Outcome] = []
    consumed = attempts = 0
    for t in c.tasks:
        _, state, start, finish, raw, sha, claim = by_id[t.identity]
        if state not in ("PENDING", "RESERVED", "COMPLETE", "FAILED", "REVIEWED", "REJECTED"):
            raise ValueError("invalid state")
        if state == "PENDING":
            if any(x is not None for x in (start, finish, raw, sha, claim)):
                raise ValueError("pending carries evidence")
        else:
            integer(start, 1, c.expires_ms-1)
            attempts += 1
            consumed += t.work_units
            if start > now_ms:
                raise ValueError("future task")
        if state in ("COMPLETE", "REVIEWED", "REJECTED"):
            if (not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_OUTPUT
                    or _result_digest(raw) != sha or canonical_json(json.loads(raw)) != raw):
                raise ValueError("result bytes or digest")
        elif raw is not None or sha is not None:
            raise ValueError("unexpected task result")
        if state in ("COMPLETE", "FAILED", "REVIEWED", "REJECTED"):
            integer(finish, start, now_ms)
        elif finish is not None:
            raise ValueError("invalid completion clock")
        if state in ("REVIEWED", "REJECTED"):
            if not isinstance(claim, str):
                raise ValueError("missing independent review")
            signed = Claim(**json.loads(claim))
            verify(signed, reviewer, "apex-research-agent-review",
                   "RESEARCHER", review_material(c, t, sha, state == "REVIEWED"))
            if not finish <= signed.signed_ms <= now_ms:
                raise ValueError("review chronology")
        elif claim is not None:
            raise ValueError("unexpected review")
        outcomes.append(Outcome(t.identity, state, t.input_sha256, sha,
                                0 if state == "PENDING" else t.work_units, start, finish))
    if consumed > c.max_units or attempts > c.max_attempts:
        raise ValueError("campaign budget history")
    states = {o.task: o.state for o in outcomes}
    # Replay dependency requirements, including chronology of prior review.
    for t in c.tasks:
        if states[t.identity] != "PENDING":
            for dep in t.depends:
                row = by_id[dep]
                if (row[1] != "REVIEWED"
                        or Claim(**json.loads(row[6])).signed_ms > by_id[t.identity][2]):
                    raise ValueError("task started before dependency review")
    ready = [t for t in c.tasks if states[t.identity] == "PENDING"
             and all(states[d] == "REVIEWED" for d in t.depends)]
    eligible = [t for t in ready if consumed+t.work_units <= c.max_units]
    eligible.sort(key=lambda t: (-Fraction(t.uncertainty_units, t.work_units), t.identity))
    blockers: set[str] = set()
    if any(o.state == "RESERVED" for o in outcomes):
        blockers.add("UNRESOLVED_RESERVED_TASK")
    if any(o.state in ("FAILED", "REJECTED") for o in outcomes):
        blockers.add("FAILED_OR_REJECTED_EVIDENCE")
    if any(o.state == "COMPLETE" for o in outcomes):
        blockers.add("INDEPENDENT_REVIEW_REQUIRED")
    if ready and not eligible:
        blockers.add("REMAINING_WORK_BUDGET_INSUFFICIENT")
    if now_ms >= c.expires_ms:
        blockers.add("CAMPAIGN_EXPIRED")
    if attempts >= c.max_attempts or consumed >= c.max_units:
        blockers.add("ATTEMPT_OR_WORK_CAP")
    next_task = (eligible[0].identity if eligible and now_ms < c.expires_ms
                 and attempts < c.max_attempts else None)
    values = (stable_hash(c), tuple(outcomes), consumed, attempts, next_task, tuple(sorted(blockers)))
    return Queue(*values, stable_hash(("apex-agent-queue-v1", values)))


def inspect(path: Path, c: Campaign, seal: Claim, custodian: TrustKey, reviewer: TrustKey,
            keys: dict[str, TrustKey], now_ms: int) -> Queue:
    integer(now_ms, seal.signed_ms, MAX_MS)
    binding = _binding(c, seal, custodian, reviewer, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN")
        return _read_state(db, c, binding, reviewer, now_ms)
    finally:
        db.close()



def run_task(task: Task, input_root: Path, keys: dict[str, TrustKey]) -> str:
    """Run a single hash-pinned offline diagnostic; no dynamic tool selection."""
    source = input_root/task.input_name
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("private regular task input required")
    data = _read(source, task.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research-only task input")
    if task.mode in ("lag", "factorial", "capacity-frontier"):
        value = native_execute(task.mode, data, keys)
    elif task.mode in ("regimes", "fingerprint"):
        value = paper_execute(task.mode, data, keys)
    elif task.mode == "monitor":
        value = surveillance_execute(task.mode, data, keys)
    elif task.mode == "experiment-ledger":
        value = provenance_execute(task.mode, data, keys)
    elif task.mode == "gap-calibration":
        value = provenance_execute(task.mode, data, keys, journal_root=input_root)
    elif task.mode in ("forecast-calibration", "capture-replication"):
        # Explicit historical as-of time is part of the pinned input so replay
        # remains deterministic; this is not an independent wall-clock proof.
        as_of = integer(data.pop("as_of_ms"), 1, MAX_MS)
        value = (calibration_execute("calibrate", data, keys, as_of)
                 if task.mode == "forecast-calibration"
                 else replication_execute(data, keys, as_of))
    elif task.mode == "opportunity-tournament":
        as_of = integer(data.pop("as_of_ms"), 1, MAX_MS)
        value = tournament_execute(data, keys, as_of)
    else:
        value = diagnostic_execute(task.mode, data, keys)
    raw = canonical_json(value)
    if len(raw.encode("utf-8")) > MAX_OUTPUT:
        raise ValueError("result byte cap")
    return raw

def step(path: Path, c: Campaign, seal: Claim, custodian: TrustKey, reviewer: TrustKey,
         keys: dict[str, TrustKey], input_root: Path, now_ms: int,
         clock: Callable[[], int] | None = None,
         guard: Callable[[Queue], None] | None = None) -> Queue:
    """Reserve one bounded task durably, then execute only fixed offline operations."""
    integer(now_ms, seal.signed_ms, MAX_MS)
    binding = _binding(c, seal, custodian, reviewer, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        state = _read_state(db, c, binding, reviewer, now_ms)
        if guard is not None:
            guard(state)
        if state.next_task is None:
            return state
        task = next(t for t in c.tasks if t.identity == state.next_task)
        db.execute("UPDATE jobs SET state='RESERVED',start=? WHERE id=?", (now_ms, task.identity))
        db.execute("COMMIT")
        try:
            raw = run_task(task, input_root, keys)
        except Exception:
            # No exception text, retries, tool escalation or new job creation.
            finish = integer(clock() if clock is not None else now_ms, now_ms, MAX_MS)
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='FAILED',finish=? WHERE id=? AND state='RESERVED'",
                       (finish, task.identity))
            db.execute("COMMIT")
        else:
            finish = integer(clock() if clock is not None else now_ms, now_ms, MAX_MS)
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='COMPLETE',finish=?,result=?,digest=? "
                       "WHERE id=? AND state='RESERVED'",
                       (finish, raw, _result_digest(raw), task.identity))
            db.execute("COMMIT")
        return inspect(path, c, seal, custodian, reviewer, keys, finish)
    finally:
        db.close()


def review_task(path: Path, c: Campaign, seal: Claim, custodian: TrustKey,
                reviewer: TrustKey, keys: dict[str, TrustKey], task_id: str,
                accept: bool, claim: Claim, now_ms: int) -> Queue:
    integer(now_ms, seal.signed_ms, MAX_MS)
    binding = _binding(c, seal, custodian, reviewer, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        state = _read_state(db, c, binding, reviewer, now_ms)
        task = next((t for t in c.tasks if t.identity == task_id), None)
        record = next((r for r in state.outcomes if r.task == task_id), None)
        if (task is None or record is None or record.state != "COMPLETE"
                or record.output_sha256 is None or record.completed_ms is None
                or not record.completed_ms <= claim.signed_ms <= now_ms):
            raise ValueError("no completed task awaiting review")
        verify(claim, reviewer, "apex-research-agent-review", "RESEARCHER",
               review_material(c, task, record.output_sha256, accept))
        db.execute("UPDATE jobs SET state=?,claim=? WHERE id=?",
                   ("REVIEWED" if accept else "REJECTED", canonical_json(claim), task_id))
        db.execute("COMMIT")
        return inspect(path, c, seal, custodian, reviewer, keys, now_ms)
    finally:
        db.close()


def result(path: Path, c: Campaign, seal: Claim, custodian: TrustKey, reviewer: TrustKey,
           keys: dict[str, TrustKey], task_id: str, now_ms: int) -> object:
    """Export exact private result for independent reconstruction and review."""
    integer(now_ms, seal.signed_ms, MAX_MS)
    binding = _binding(c, seal, custodian, reviewer, keys)
    db = _connect(path)
    try:
        db.execute("BEGIN")
        queue = _read_state(db, c, binding, reviewer, now_ms)
        record = next((o for o in queue.outcomes if o.task == task_id), None)
        if record is None or record.output_sha256 is None:
            raise ValueError("task has no completed result")
        row = db.execute("SELECT result FROM jobs WHERE id=?", (task_id,)).fetchone()
        return {"task": task_id, "output_sha256": record.output_sha256,
                "result": json.loads(row[0]), "authority": "OFFLINE_AGENT_RESEARCH_ONLY"}
    finally:
        db.close()
