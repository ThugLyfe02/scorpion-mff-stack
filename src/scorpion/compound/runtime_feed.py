"""Prospective, read-only bridge from the approved Discord runtime signal journal.

Historical rows at initial enrollment are deliberately skipped. Source row identity
and cursor advance are committed atomically with every observation or rejection.
No raw messages, Discord IDs, or brokerage credentials are copied into the lake.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..config import CHANNELS
from .ledger import Event, IntegrityError, Lake, digest, utc

_ROW = (
    "SELECT rowid AS rid,event_id,kind,contract_key,source_ts_utc,received_ts_utc,"
    "parser_version,json_extract(payload_json,'$.channel_id') AS channel_id,"
    "json_extract(payload_json,'$.author_id') AS author_id FROM signal_events"
)


def canonical_contract(value: str) -> str:
    """Canonical exact option identity; never map underlying or nearest strike."""
    parts = value.split("|")
    if len(parts) != 4:
        raise ValueError("exact option identity required")
    root, side, strike, expiry = parts
    if not re.fullmatch(r"[A-Z0-9]{1,6}", root) or side not in {"CALL", "PUT"}:
        raise ValueError("invalid option identity")
    try:
        number = Decimal(strike)
        expiry_date = date.fromisoformat(expiry)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid option identity") from exc
    if (
        not number.is_finite()
        or not 0 < number <= 99999
        or number.as_tuple().exponent not in range(-3, 6)
    ):
        raise ValueError("invalid option strike")
    return f"{root}|{side}|{format(number.normalize(), 'f')}|{expiry_date.isoformat()}"


@dataclass(frozen=True, slots=True)
class RuntimeFeedPolicy:
    source: str
    channel_ids: tuple[str, ...]
    author_ids: tuple[str, ...]
    contracts: tuple[str, ...]
    tick_sizes: dict[str, float]
    hypothetical_size: int = 1
    max_age_seconds: int = 30
    batch: int = 1000

    def checked(self) -> dict[str, Any]:
        if not self.source or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", self.source):
            raise ValueError("explicit source identity required")
        if (
            not self.channel_ids
            or not set(self.channel_ids) <= {CHANNELS["options-king"]}
            or not self.author_ids
            or any(not x.isdigit() for x in self.author_ids)
            or not self.contracts
            or len(self.contracts) > 1000
            or not 1 <= self.max_age_seconds <= 3600
            or not 1 <= self.batch <= 10000
        ):
            raise ValueError("explicit Options King, author and contract allowlists required")
        checked = asdict(self)
        # Freeze the effective sets, not a user's ordering.
        checked["channel_ids"] = sorted(set(self.channel_ids))
        checked["author_ids"] = sorted(set(self.author_ids))
        checked["contracts"] = sorted({canonical_contract(x) for x in self.contracts})
        ticks = {canonical_contract(k): v for k, v in self.tick_sizes.items()}
        if (
            len(ticks) != len(self.tick_sizes)
            or set(ticks) != set(checked["contracts"])
            or any(
                type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in ticks.values()
            )
            or type(self.hypothetical_size) is not int
            or not 1 <= self.hypothetical_size <= 100
        ):
            raise ValueError("explicit per-contract ticks and bounded hypothetical quantity required")
        checked["tick_sizes"] = ticks
        return checked


def _fingerprint(row: sqlite3.Row) -> str:
    return digest(dict(row))


class RuntimeSignalFeed:
    def __init__(self, lake: Lake, runtime: Path, policy: RuntimeFeedPolicy):
        if not runtime.is_file() or runtime.resolve() == lake.path.resolve():
            raise ValueError("existing separate runtime DB required")
        self.lake, self.runtime, self.policy = lake, runtime.resolve(), policy
        self.config = policy.checked()
        # Only publish the fingerprint, not the private author/channel allowlist.
        self.policy_hash = digest(self.config)
        self.checkpoint_source = f"runtime-checkpoint:{policy.source}"

    def _last(self, db: sqlite3.Connection) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND kind='OBSERVATION_CHECKPOINT' "
            "ORDER BY seq DESC LIMIT 1",
            (self.checkpoint_source,),
        ).fetchone()
        if row is None:
            return None
        record = Lake._record(row)
        record.verify(record.previous)
        data = record.body["payload"]
        if data["policy_hash"] != self.policy_hash:
            raise IntegrityError("runtime feed policy changed; new source identity required")
        return dict(data)

    def _checkpoint(
        self,
        db: sqlite3.Connection,
        last: sqlite3.Row | None,
        stamp: str,
        mode: str,
        *,
        count: int,
        caught_up: bool = False,
    ) -> dict[str, Any]:
        payload = {
            "policy_hash": self.policy_hash,
            "rowid": last["rid"] if last else 0,
            "row_hash": _fingerprint(last) if last else "0" * 64,
            "mode": mode,
            "observed_rows": count,
            "caught_up": caught_up,
            "polled_at": stamp,
            "authority": "RESEARCH_ONLY",
            "execution_authority": False,
        }
        e = Event(
            "OBSERVATION_CHECKPOINT",
            self.checkpoint_source,
            digest(payload),
            self.policy.source,
            stamp,
            stamp,
            "OBSERVED",
            payload,
        )
        Lake._insert(db, e.body(), stamp)
        return payload

    def _convert(self, row: sqlite3.Row, stamp: str) -> Event:
        occurred, upstream_receipt = stamp, stamp
        reason = None
        subject = "UNRESOLVED"
        try:
            occurred = utc(row["source_ts_utc"])
            upstream_receipt = utc(row["received_ts_utc"])
            if not occurred <= upstream_receipt <= stamp:
                raise ValueError("clock inversion")
        except (ValueError, TypeError, AttributeError):
            occurred = upstream_receipt = stamp
            reason = "INVALID_RUNTIME_CLOCK"
        if reason is None and (
            row["channel_id"] not in self.config["channel_ids"]
            or row["author_id"] not in self.config["author_ids"]
        ):
            reason = "OUTSIDE_AUTHORIZED_SIGNAL_SCOPE"
        if reason is None and row["kind"] != "ENTRY":
            reason = "NON_ENTRY_OR_AMBIGUOUS"
        if reason is None:
            try:
                subject = canonical_contract(row["contract_key"] or "")
                if subject not in self.config["contracts"]:
                    reason = "CONTRACT_NOT_SUBSCRIBED"
                elif datetime.fromisoformat(subject.rsplit("|", 1)[1]).date() <= (
                    datetime.fromisoformat(occurred).astimezone(ZoneInfo("America/New_York")).date()
                ):
                    reason = "SAME_DAY_OR_EXPIRED_CONTRACT"
            except (ValueError, InvalidOperation):
                reason = "UNRESOLVED_CONTRACT"
        if reason is None and datetime.fromisoformat(stamp) - datetime.fromisoformat(occurred) > (
            timedelta(seconds=self.policy.max_age_seconds)
        ):
            reason = "STALE_RUNTIME_SIGNAL"
        payload: dict[str, Any]
        if reason:
            kind, payload = "REJECTION", {"reason": reason, "row_hash": _fingerprint(row)}
        else:
            kind, payload = (
                "SIGNAL",
                {
                    "hypothetical_side": 1,
                    "hypothetical_size": self.policy.hypothetical_size,
                    "tick_size": self.config["tick_sizes"][subject],
                    "runtime_row_hash": _fingerprint(row),
                    "runtime_receipt": upstream_receipt,
                    "authority": "RESEARCH_ONLY",
                },
            )
        return Event(
            kind,
            self.policy.source,
            str(row["event_id"]),
            subject,
            occurred,
            stamp,
            "OBSERVED",
            payload,
        )

    def poll(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Initial call arms at tip; later calls ingest only newly committed rows.

        Replacing or vacuum-rewriting the runtime DB may invalidate the cursor.
        Fail closed on disappearance, mutation, or sequence holes. Operators must
        investigate and explicitly name a new stream rather than silently reset.
        """
        source = sqlite3.connect(self.runtime.as_uri() + "?mode=ro", uri=True)
        source.row_factory = sqlite3.Row
        try:
            source.execute("PRAGMA query_only=ON")
            source.execute("BEGIN")
            # Source and target locks never acquire in the other order here.
            with self.lake.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                stamp = utc(now or datetime.now(UTC))
                previous = self._last(db)
                if previous is None:
                    last = source.execute(_ROW + " ORDER BY rowid DESC LIMIT 1").fetchone()
                    point = self._checkpoint(db, last, stamp, "ARM_AT_TIP", count=0)
                    db.commit()
                    return {"armed": True, "cursor": point["rowid"], "observed": 0, "rejected": 0}
                rid = int(previous["rowid"])
                if rid:
                    anchor = source.execute(_ROW + " WHERE rowid=?", (rid,)).fetchone()
                    if anchor is None or _fingerprint(anchor) != previous["row_hash"]:
                        raise IntegrityError(
                            "runtime cursor lost or mutated; operator review required"
                        )
                entries = source.execute(
                    _ROW + " WHERE rowid>? ORDER BY rowid LIMIT ?",
                    (rid, self.policy.batch),
                ).fetchall()
                observed = rejected = 0
                for offset, row in enumerate(entries, 1):
                    if row["rid"] != rid + offset:
                        raise IntegrityError("runtime rowid gap; cannot certify complete observation")
                    e = self._convert(row, stamp)
                    Lake._insert(db, e.body(), stamp)
                    observed += e.kind == "SIGNAL"
                    rejected += e.kind == "REJECTION"
                if entries:
                    self._checkpoint(
                        db,
                        entries[-1],
                        stamp,
                        "ADVANCE",
                        count=len(entries),
                        caught_up=len(entries) < self.policy.batch,
                    )
                elif (
                    not previous.get("polled_at")
                    or datetime.fromisoformat(stamp) - datetime.fromisoformat(previous["polled_at"])
                    >= timedelta(seconds=30)
                    or previous.get("caught_up") is not True
                ):
                    # A successful idle read is evidence too. Persist at most one
                    # per 30 seconds, including after draining a full page.
                    last = source.execute(_ROW + " WHERE rowid=?", (rid,)).fetchone() if rid else None
                    self._checkpoint(db, last, stamp, "HEARTBEAT", count=0, caught_up=True)
                db.commit()
                return {
                    "armed": False,
                    "cursor": rid + len(entries),
                    "observed": observed,
                    "rejected": rejected,
                }
        finally:
            source.close()
