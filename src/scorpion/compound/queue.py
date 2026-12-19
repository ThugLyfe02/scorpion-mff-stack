"""Durable, fenced, bounded research jobs in the evidence lake transaction domain.

A process dying after computing cannot produce a half-published result. Completion
atomically writes the evidence and transitions the lease. Expired workers cannot
commit a result after another worker reclaims the lease.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from .ledger import Event, IntegrityError, Lake, Record, canonical, digest, utc

_QUEUE_SQL = """
CREATE TABLE IF NOT EXISTS compound_pipelines (
    pipeline TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    cursor_seq INTEGER NOT NULL,
    cursor_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS compound_jobs (
    job_id TEXT PRIMARY KEY,
    pipeline TEXT NOT NULL REFERENCES compound_pipelines(pipeline),
    stage TEXT NOT NULL CHECK(stage IN ('ENROLL','SCORE','EXECUTION')),
    subject TEXT NOT NULL,
    input_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    due TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('READY','LEASED','DONE','DEAD')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    lease_owner TEXT,
    lease_token TEXT,
    lease_until TEXT,
    result_id TEXT,
    last_failure TEXT,
    UNIQUE(pipeline,stage,input_id)
);
CREATE INDEX IF NOT EXISTS compound_jobs_due
 ON compound_jobs(pipeline,state,due,lease_until,job_id);
"""


@dataclass(frozen=True, slots=True)
class Job:
    job_id: str
    stage: str
    subject: str
    input_id: str
    payload: dict[str, Any]
    due: str
    attempts: int
    max_attempts: int
    lease_token: str
    lease_until: str


@dataclass(frozen=True, slots=True)
class NewJob:
    stage: str
    subject: str
    input_id: str
    payload: dict[str, Any]
    due: str
    max_attempts: int = 4


class ResearchQueue:
    def __init__(self, lake: Lake, pipeline: str, config: dict[str, Any]):
        if not pipeline.strip() or len(pipeline) > 100:
            raise ValueError("invalid pipeline identifier")
        self.lake = lake
        self.pipeline = pipeline
        self.config = json.loads(canonical(config))
        self.config_hash = digest(self.config)
        with lake.connection() as db:
            db.executescript(_QUEUE_SQL)
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT * FROM compound_pipelines WHERE pipeline=?", (pipeline,)
            ).fetchone()
            if prior and (
                prior["config_hash"] != self.config_hash
                or prior["config_json"] != canonical(self.config)
            ):
                raise IntegrityError("pipeline configuration cannot be silently changed")
            if not prior:
                db.execute(
                    "INSERT INTO compound_pipelines VALUES (?,?,?,?,?)",
                    (pipeline, self.config_hash, canonical(self.config), 0, "0" * 64),
                )
            db.commit()

    def _job_id(self, stage: str, input_id: str) -> str:
        return digest([self.pipeline, self.config_hash, stage, input_id])

    def _enqueue(self, db: sqlite3.Connection, request: NewJob) -> str:
        if (
            request.stage not in {"ENROLL", "SCORE", "EXECUTION"}
            or not 1 <= request.max_attempts <= 20
        ):
            raise ValueError("invalid stage or attempt budget")
        if not request.subject.strip():
            raise ValueError("empty subject")
        parent = db.execute(
            "SELECT subject FROM compound_events WHERE event_id=?", (request.input_id,)
        ).fetchone()
        if parent is None or parent["subject"] != request.subject:
            raise IntegrityError("job input is missing or belongs to a different subject")
        job_id = self._job_id(request.stage, request.input_id)
        body = canonical(request.payload)
        due = utc(request.due)
        row = db.execute("SELECT * FROM compound_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row:
            # Retry delays change the mutable due time; identity/payload do not.
            if row["payload"] != body or row["max_attempts"] != request.max_attempts:
                raise IntegrityError("job identity reused for different work")
            return job_id
        db.execute(
            """INSERT INTO compound_jobs
            (job_id,pipeline,stage,subject,input_id,payload,due,state,max_attempts)
            VALUES (?,?,?,?,?,?,?,'READY',?)""",
            (
                job_id,
                self.pipeline,
                request.stage,
                request.subject,
                request.input_id,
                body,
                due,
                request.max_attempts,
            ),
        )
        return job_id

    def discover(self, *, batch: int = 1000) -> tuple[int, int]:
        """Atomically move the cursor over a verified contiguous prefix and enqueue work."""
        if not 1 <= batch <= 10000:
            raise ValueError("invalid discovery batch")
        with self.lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT cursor_seq,cursor_hash FROM compound_pipelines WHERE pipeline=?",
                (self.pipeline,),
            ).fetchone()
            seq, previous = int(row[0]), str(row[1])
            initial = seq
            if seq:
                anchor = db.execute(
                    "SELECT digest FROM compound_events WHERE seq=?", (seq,)
                ).fetchone()
                if anchor is None or anchor[0] != previous:
                    raise IntegrityError("research cursor anchor lost")
            records = db.execute(
                "SELECT * FROM compound_events WHERE seq>? ORDER BY seq LIMIT ?", (seq, batch)
            ).fetchall()
            discovered = 0
            for raw in records:
                event = Lake._record(raw)
                if event.seq != seq + 1:
                    raise IntegrityError("research discovery sequence gap")
                event.verify(previous)
                seq, previous = event.seq, event.digest
                if (
                    event.body["kind"] == "SIGNAL"
                    and event.body["provenance"] == "OBSERVED"
                    and event.body["source"] == self.config["signal_source"]
                ):
                    self._enqueue(
                        db,
                        NewJob("ENROLL", event.body["subject"], event.event_id, {}, event.ingested),
                    )
                    self._enqueue(
                        db,
                        NewJob(
                            "EXECUTION",
                            event.body["subject"],
                            event.event_id,
                            {},
                            utc(
                                datetime.fromisoformat(event.ingested)
                                + timedelta(seconds=self.config["horizon_seconds"])
                            ),
                        ),
                    )
                    discovered += 1
            db.execute(
                "UPDATE compound_pipelines SET cursor_seq=?,cursor_hash=? WHERE pipeline=?",
                (seq, previous, self.pipeline),
            )
            db.commit()
        return seq - initial, discovered

    def _audit(
        self,
        db: sqlite3.Connection,
        row: sqlite3.Row,
        action: str,
        stamp: str,
        extra: dict[str, Any],
    ) -> str:
        body = {
            "pipeline": self.pipeline,
            "config_hash": self.config_hash,
            "job": row["job_id"],
            "stage": row["stage"],
            "input_id": row["input_id"],
            "attempt": row["attempts"],
            "action": action,
            **extra,
            "execution_authority": False,
        }
        event = Event(
            "RESEARCH_JOB",
            "supervisor",
            digest([row["job_id"], row["attempts"], action]),
            row["subject"],
            stamp,
            stamp,
            "OBSERVED",
            body,
        )
        return Lake._insert(db, event.body(), stamp)

    def claim(
        self,
        worker: str,
        *,
        lease_seconds: int = 30,
        now: datetime | None = None,
    ) -> Job | None:
        if not worker.strip() or not 1 <= lease_seconds <= 3600:
            raise ValueError("invalid worker or lease")
        with self.lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            moment = now or datetime.now(UTC)
            stamp = utc(moment)
            # A crash on the final attempt is terminal and observable, not an eternal lease.
            expired = db.execute(
                """SELECT * FROM compound_jobs WHERE pipeline=? AND state='LEASED'
                   AND lease_until<=? AND attempts>=max_attempts ORDER BY job_id""",
                (self.pipeline, stamp),
            ).fetchall()
            for row in expired:
                self._audit(db, row, "DEAD_AFTER_LEASE", stamp, {})
                db.execute(
                    """UPDATE compound_jobs SET state='DEAD',last_failure='LEASE_EXHAUSTED',
                       lease_owner=NULL,lease_token=NULL,lease_until=NULL WHERE job_id=?""",
                    (row["job_id"],),
                )
            row = db.execute(
                """SELECT * FROM compound_jobs WHERE pipeline=? AND attempts<max_attempts
                   AND due<=? AND (state='READY' OR (state='LEASED' AND lease_until<=?))
                   ORDER BY CASE stage WHEN 'ENROLL' THEN 0 WHEN 'SCORE' THEN 1 ELSE 2 END,
                   due,job_id LIMIT 1""",
                (self.pipeline, stamp, stamp),
            ).fetchone()
            if row is None:
                db.commit()
                return None
            token = uuid.uuid4().hex
            until = utc(moment + timedelta(seconds=lease_seconds))
            db.execute(
                """UPDATE compound_jobs SET state='LEASED',attempts=attempts+1,lease_owner=?,
                   lease_token=?,lease_until=? WHERE job_id=?""",
                (worker, token, until, row["job_id"]),
            )
            current = db.execute(
                "SELECT * FROM compound_jobs WHERE job_id=?", (row["job_id"],)
            ).fetchone()
            self._audit(db, current, "CLAIM", stamp, {"reclaimed": row["state"] == "LEASED"})
            db.commit()
            return Job(
                current["job_id"],
                current["stage"],
                current["subject"],
                current["input_id"],
                json.loads(current["payload"]),
                current["due"],
                current["attempts"],
                current["max_attempts"],
                token,
                until,
            )

    def _leased(self, db: sqlite3.Connection, job: Job, stamp: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM compound_jobs WHERE job_id=? AND pipeline=?",
            (job.job_id, self.pipeline),
        ).fetchone()
        if (
            row is None
            or row["state"] != "LEASED"
            or row["lease_token"] != job.lease_token
            or row["lease_until"] <= stamp
            or row["attempts"] != job.attempts
            or row["stage"] != job.stage
            or row["subject"] != job.subject
            or row["input_id"] != job.input_id
        ):
            raise IntegrityError("stale or expired worker lease")
        return cast(sqlite3.Row, row)

    def finish(
        self,
        job: Job,
        output: Event,
        *,
        followups: tuple[NewJob, ...] = (),
        now: datetime | None = None,
    ) -> str:
        allowed = {
            "ENROLL": "CAMPAIGN_CASE",
            "SCORE": "CAMPAIGN_RESULT",
            "EXECUTION": "COUNTERFACTUAL",
        }
        expected_source = {
            "ENROLL": "supervised-campaign",
            "SCORE": "supervised-campaign",
            "EXECUTION": "supervised-execution",
        }
        if (
            output.kind != allowed[job.stage]
            or output.subject != job.subject
            or output.source != expected_source[job.stage]
            or output.source_id != job.job_id
        ):
            raise IntegrityError("job cannot produce an unrelated or privileged event")
        with self.lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            stamp = utc(now or datetime.now(UTC))
            row = self._leased(db, job, stamp)
            result_id = Lake._insert(db, output.body(), stamp)
            for request in followups:
                if job.stage != "ENROLL" or request.stage != "SCORE" or request.input_id != result_id:
                    raise IntegrityError("invalid stage transition")
                self._enqueue(db, request)
            self._audit(db, row, "COMPLETE", stamp, {"result_id": result_id})
            db.execute(
                """UPDATE compound_jobs SET state='DONE',result_id=?,lease_owner=NULL,
                   lease_token=NULL,lease_until=NULL WHERE job_id=?""",
                (result_id, job.job_id),
            )
            db.commit()
        return result_id

    def fail(self, job: Job, failure: str, *, now: datetime | None = None) -> None:
        # Only exception class/category is persisted, not raw credential-bearing messages.
        if not failure or len(failure) > 100 or not failure.replace("_", "").isalnum():
            raise ValueError("invalid failure category")
        with self.lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            moment = now or datetime.now(UTC)
            stamp = utc(moment)
            row = self._leased(db, job, stamp)
            terminal = job.attempts >= job.max_attempts
            next_due = utc(moment + timedelta(seconds=min(300, 2**job.attempts)))
            self._audit(db, row, "DEAD" if terminal else "RETRY", stamp, {"failure": failure})
            db.execute(
                """UPDATE compound_jobs SET state=?,due=?,last_failure=?,lease_owner=NULL,
                   lease_token=NULL,lease_until=NULL WHERE job_id=?""",
                ("DEAD" if terminal else "READY", next_due, failure, job.job_id),
            )
            db.commit()

    def state(self) -> dict[str, Any]:
        with self.lake.connection() as db:
            cursor = db.execute(
                "SELECT cursor_seq,cursor_hash FROM compound_pipelines WHERE pipeline=?",
                (self.pipeline,),
            ).fetchone()
            counts = {
                f"{r[0]}:{r[1]}": r[2]
                for r in db.execute(
                    """SELECT stage,state,count(*) FROM compound_jobs WHERE pipeline=?
                   GROUP BY stage,state ORDER BY stage,state""",
                    (self.pipeline,),
                )
            }
            return {
                "pipeline": self.pipeline,
                "config_hash": self.config_hash,
                "cursor_sequence": cursor[0],
                "cursor_hash": cursor[1],
                "jobs": counts,
                "execution_authority": False,
            }

    def reconcile(self) -> dict[str, int]:
        """Independently reconstruct job inventory and terminal states from the ledger.

        This is deliberately a full scan for startup/maintenance, not the signal hot path.
        The durable ledger identifies expected jobs even if mutable queue rows disappeared.
        """
        with self.lake.connection() as db:
            db.execute("BEGIN")
            pipeline = db.execute(
                "SELECT * FROM compound_pipelines WHERE pipeline=?", (self.pipeline,)
            ).fetchone()
            if pipeline is None or digest(json.loads(pipeline["config_json"])) != self.config_hash:
                raise IntegrityError("pipeline policy mismatch")
            cursor_seq = pipeline["cursor_seq"]
            cursor_hash = pipeline["cursor_hash"]
            rows = db.execute("SELECT * FROM compound_events ORDER BY seq").fetchall()
            expected: dict[str, tuple[str, str]] = {}
            states: dict[str, tuple[str, int, str | None]] = {}
            results: dict[str, Record] = {}
            previous = "0" * 64
            found = cursor_seq == 0 and cursor_hash == previous
            for seq, raw in enumerate(rows, 1):
                rec = Lake._record(raw)
                if rec.seq != seq:
                    raise IntegrityError("reconstruction sequence gap")
                rec.verify(previous)
                previous = rec.digest
                if seq == cursor_seq:
                    found = previous == cursor_hash
                body = rec.body
                payload = body["payload"]
                if (
                    seq <= cursor_seq
                    and body["kind"] == "SIGNAL"
                    and body["provenance"] == "OBSERVED"
                    and body["source"] == self.config["signal_source"]
                ):
                    for stage in ("ENROLL", "EXECUTION"):
                        expected[self._job_id(stage, rec.event_id)] = (stage, rec.event_id)
                if (
                    body["kind"] in {"CAMPAIGN_CASE", "CAMPAIGN_RESULT", "COUNTERFACTUAL"}
                    and payload.get("pipeline") == self.pipeline
                ):
                    results[rec.event_id] = rec
                    if body["kind"] == "CAMPAIGN_CASE" and payload["status"] == "ENROLLED":
                        expected[self._job_id("SCORE", rec.event_id)] = ("SCORE", rec.event_id)
                if body["kind"] != "RESEARCH_JOB" or payload.get("pipeline") != self.pipeline:
                    continue
                jid = payload["job"]
                if jid not in expected or payload["config_hash"] != self.config_hash:
                    raise IntegrityError("orphan queue audit event")
                old_state, old_attempt, _ = states.get(jid, ("READY", 0, None))
                action, attempt = payload["action"], payload["attempt"]
                if action == "CLAIM":
                    if old_state not in {"READY", "LEASED"} or attempt != old_attempt + 1:
                        raise IntegrityError("invalid claim history")
                    states[jid] = ("LEASED", attempt, None)
                elif action in {"COMPLETE", "RETRY", "DEAD", "DEAD_AFTER_LEASE"}:
                    if old_state != "LEASED" or attempt != old_attempt:
                        raise IntegrityError("invalid completion history")
                    result_id = payload.get("result_id")
                    if action == "COMPLETE":
                        result = results.get(result_id)
                        if result is None or result.body["source_id"] != jid:
                            raise IntegrityError("missing or unrelated completed result")
                        state = "DONE"
                    else:
                        state = "READY" if action == "RETRY" else "DEAD"
                    states[jid] = (state, attempt, result_id)
                else:
                    raise IntegrityError("unknown queue audit action")
            if not found:
                raise IntegrityError("queue cursor not found in evidence chain")
            actual = {
                row["job_id"]: row
                for row in db.execute(
                    "SELECT * FROM compound_jobs WHERE pipeline=?", (self.pipeline,)
                )
            }
            if set(actual) != set(expected):
                raise IntegrityError("queue inventory differs from reconstructed evidence")
            for jid, (stage, input_id) in expected.items():
                row = actual[jid]
                state, attempts, result_id = states.get(jid, ("READY", 0, None))
                if (
                    row["stage"] != stage
                    or row["input_id"] != input_id
                    or row["state"] != state
                    or row["attempts"] != attempts
                    or row["result_id"] != result_id
                    or (state == "LEASED") != bool(row["lease_token"] and row["lease_until"])
                ):
                    raise IntegrityError("mutable job state differs from audit reconstruction")
            db.commit()
        return {"verified_jobs": len(expected), "audited_jobs": len(states)}

    def input(self, job: Job) -> Record:
        record = self.lake.get(job.input_id)
        record.verify(record.previous)
        return record
