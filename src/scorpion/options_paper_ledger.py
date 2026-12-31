"""Isolated options paper intent and observation ledger; never submits an order.

All prices are integer US cents per share. Standard contract multiplier 100.
The operator and transport must authenticate independently of this journal.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .provenance import canonical_json, stable_hash

_TERMINAL = frozenset({"FILLED", "CANCELLED", "REJECTED", "EXPIRED"})
_BUY_STAGES = {"ENTRY": 30, "DIP": 40, "REENTRY": 30}
_SELL_STAGES = frozenset({"TRIM", "CLOSE", "FLATTEN"})
_LIMIT = 10**12
_SCHEMA = """
CREATE TABLE IF NOT EXISTS option_campaign_pin (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    account TEXT NOT NULL,
    portfolio_cap_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS option_calls (
    call_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    budget_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS option_intents (
    intent_id TEXT PRIMARY KEY,
    source_event TEXT NOT NULL UNIQUE,
    call_id TEXT NOT NULL REFERENCES option_calls(call_id),
    action TEXT NOT NULL, qty INTEGER NOT NULL, limit_cents INTEGER NOT NULL,
    fee_cents INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'PREPARED',
    filled INTEGER NOT NULL DEFAULT 0, broker_id TEXT UNIQUE, review_ref TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS option_stage_once
ON option_intents(call_id, action) WHERE action IN ('ENTRY','DIP','REENTRY');
CREATE TABLE IF NOT EXISTS option_screenshot_bindings (
    intent_id TEXT PRIMARY KEY REFERENCES option_intents(intent_id),
    evidence_sha256 TEXT NOT NULL UNIQUE, journal_head TEXT NOT NULL,
    review_sha256 TEXT NOT NULL, source_deadline_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS option_screenshot_dispatch_evidence (
    intent_id TEXT PRIMARY KEY REFERENCES option_intents(intent_id),
    quote_sha256 TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS option_screenshot_quote_receipts (
    intent_id TEXT NOT NULL REFERENCES option_intents(intent_id),
    phase TEXT NOT NULL CHECK(phase IN ('RESERVATION','DISPATCH')),
    quote_sha256 TEXT NOT NULL UNIQUE,
    event_ns INTEGER NOT NULL, decision_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
    envelope_json TEXT NOT NULL, receipt_sha256 TEXT NOT NULL,
    PRIMARY KEY(intent_id, phase)
);
CREATE TABLE IF NOT EXISTS option_opening_history (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    history_sha256 TEXT NOT NULL, count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS option_dispatch_claims (
    intent_id TEXT NOT NULL REFERENCES option_intents(intent_id),
    operation TEXT NOT NULL, permit_sha256 TEXT NOT NULL UNIQUE,
    PRIMARY KEY(intent_id, operation)
);
CREATE TABLE IF NOT EXISTS option_observations (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id TEXT NOT NULL REFERENCES option_intents(intent_id),
    evidence_ref TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
    filled INTEGER NOT NULL, broker_id TEXT NOT NULL
);
"""


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise ValueError("invalid identifier")
    return value


def _amount(value: int, *, positive: bool = False) -> int:
    if type(value) is not int or not (1 if positive else 0) <= value <= _LIMIT:
        raise ValueError("bounded integer amount required")
    return value


def validate_symbol(symbol: str) -> str:
    """Validate unadjusted OCC-style symbol syntax; broker metadata is separate."""
    match = re.fullmatch(r"([A-Z]{1,6})(\d{6})([CP])(\d{8})", symbol)
    if match is None:
        raise ValueError("invalid standard option symbol")
    expiry = match[2]
    date(2000 + int(expiry[:2]), int(expiry[2:4]), int(expiry[4:]))
    if int(match[4]) == 0:
        raise ValueError("invalid strike")
    return symbol


@dataclass(frozen=True, slots=True)
class Intent:
    call_id: str
    event_id: str
    action: str
    quantity: int
    premium_cents: int
    max_fee_cents_per_contract: int

    def __post_init__(self) -> None:
        _identifier(self.call_id)
        _identifier(self.event_id)
        if self.action not in _BUY_STAGES and self.action not in _SELL_STAGES:
            raise ValueError("unsupported action")
        _amount(self.quantity, positive=True)
        _amount(self.premium_cents, positive=True)
        _amount(self.max_fee_cents_per_contract)
        _amount(self.quantity * self.unit_cost, positive=True)

    @property
    def unit_cost(self) -> int:
        return self.premium_cents * 100 + self.max_fee_cents_per_contract

    @property
    def buy(self) -> bool:
        return self.action in _BUY_STAGES

    @property
    def identity(self) -> str:
        # Event identity intentionally excludes mutable economics: changed proposals conflict.
        return "ok-" + hashlib.sha256(self.event_id.encode()).hexdigest()[:40]


@dataclass(frozen=True, slots=True)
class Observation:
    account: str
    client_id: str
    broker_id: str
    evidence_ref: str
    symbol: str
    side: str
    quantity: int
    limit_cents: int
    filled: int
    state: str

    def __post_init__(self) -> None:
        for value in (self.account, self.client_id, self.broker_id, self.evidence_ref):
            _identifier(value)
        validate_symbol(self.symbol)
        _amount(self.quantity, positive=True)
        _amount(self.limit_cents, positive=True)
        _amount(self.filled)
        if self.side not in {"buy", "sell"} or self.filled > self.quantity:
            raise ValueError("invalid broker quantity or side")
        if self.state not in _TERMINAL | {"WORKING", "PARTIAL"}:
            raise ValueError("unrecognized broker state")
        if self.state == "FILLED" and self.filled != self.quantity:
            raise ValueError("incomplete filled status")
        if self.state == "PARTIAL" and not 0 < self.filled < self.quantity:
            raise ValueError("invalid partial status")
        if self.state in {"WORKING", "REJECTED"} and self.filled != 0:
            raise ValueError("unexpected fill")
        if self.state in {"CANCELLED", "EXPIRED"} and self.filled == self.quantity:
            raise ValueError("terminal state conflicts with full fill")


class OptionPaperLedger:
    """Transactional reservation and reconciliation, not an execution authorization."""

    def __init__(self, path: Path, account: str, portfolio_cap_cents: int) -> None:
        self.path = path
        self.account = _identifier(account)
        self.portfolio_cap_cents = _amount(portfolio_cap_cents, positive=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
        with self._write() as db:
            db.execute(
                "INSERT OR IGNORE INTO option_campaign_pin VALUES (1,?,?)",
                (self.account, self.portfolio_cap_cents),
            )
            row = db.execute("SELECT * FROM option_campaign_pin").fetchone()
            if (row["account"], row["portfolio_cap_cents"]) != (
                self.account, self.portfolio_cap_cents,
            ):
                raise ValueError("campaign pin mismatch")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA busy_timeout=5000")
        return db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def register_call(self, call_id: str, symbol: str, equity_cents: int) -> int:
        """Freeze 2% budget. Reopening the same generation cannot refresh equity."""
        _identifier(call_id)
        validate_symbol(symbol)
        budget = _amount(equity_cents, positive=True) * 2 // 100
        if not budget:
            raise ValueError("zero call budget")
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO option_calls VALUES (?,?,?)",
                       (call_id, symbol, budget))
            row = db.execute("SELECT * FROM option_calls WHERE call_id=?", (call_id,)).fetchone()
            if (row["symbol"], row["budget_cents"]) != (symbol, budget):
                raise ValueError("call generation conflict")
        return budget

    @staticmethod
    def _reserve(row: sqlite3.Row) -> int:
        if row["action"] not in _BUY_STAGES:
            return 0
        qty = row["filled"] if row["state"] in _TERMINAL else row["qty"]
        return int(qty * (row["limit_cents"] * 100 + row["fee_cents"]))

    def prepare(self, intent: Intent) -> str:
        """Atomically reserve cost or confirmed long inventory for review."""
        with self._write() as db:
            return self._prepare(db, intent)

    def prepare_screenshot(
        self, intent: Intent, *, symbol: str, equity_cents: int,
        evidence_sha256: str, journal_head: str, review_sha256: str,
        source_deadline_ns: int, quote_receipt: dict[str, object] | None = None,
    ) -> str:
        """One transaction: freeze call budget, reserve risk and bind evidence.

        The caller is the trusted screenshot admission service, not an upload
        client. A tagged intent cannot be dispatched through the legacy route.
        """
        if intent.action != "ENTRY" or any(
            not re.fullmatch(r"[a-f0-9]{64}", v)
            for v in (evidence_sha256, journal_head, review_sha256)
        ) or type(source_deadline_ns) is not int or not 0 < source_deadline_ns < 2**63:
            raise ValueError("screenshot reservation scope")
        validate_symbol(symbol)
        budget = _amount(equity_cents, positive=True)*2//100
        if not budget:
            raise ValueError("zero call budget")
        with self._write() as db:
            # Never retroactively retag a legacy intent, even if the economics match.
            existing = db.execute(
                "SELECT 1 FROM option_intents WHERE intent_id=?", (intent.identity,),
            ).fetchone()
            if existing is not None:
                raise ValueError("screenshot intent already consumed")
            db.execute("INSERT OR IGNORE INTO option_calls VALUES (?,?,?)",
                       (intent.call_id, symbol, budget))
            row = db.execute("SELECT * FROM option_calls WHERE call_id=?",
                             (intent.call_id,)).fetchone()
            if (row["symbol"], row["budget_cents"]) != (symbol, budget):
                raise ValueError("call generation conflict")
            client_id = self._prepare(db, intent)
            db.execute("INSERT INTO option_screenshot_bindings VALUES (?,?,?,?,?)",
                       (client_id, evidence_sha256, journal_head, review_sha256, source_deadline_ns))
            if quote_receipt is not None:
                self._record_quote(db, client_id, "RESERVATION", quote_receipt, source_deadline_ns)
        return client_id

    @staticmethod
    def _record_quote(
        db: sqlite3.Connection, client_id: str, phase: str,
        receipt: dict[str, object], deadline: int,
    ) -> None:
        if set(receipt) != {"quote_sha256", "event_ns", "decision_ns", "expires_ns",
                            "envelope_json"}:
            raise ValueError("invalid quote receipt roster")
        quote_id = receipt["quote_sha256"]
        event, decision, expiry = (receipt[key] for key in ("event_ns", "decision_ns", "expires_ns"))
        raw = receipt["envelope_json"]
        if (not isinstance(quote_id, str) or not re.fullmatch(r"[a-f0-9]{64}", quote_id)
                or type(event) is not int or type(decision) is not int or type(expiry) is not int
                or not 0 < event <= decision < expiry <= deadline
                or not isinstance(raw, str) or len(raw.encode()) > 16_384):
            raise ValueError("invalid quote receipt bounds")
        envelope = json.loads(raw)
        if (not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}
                or not isinstance(envelope["payload"], dict)
                or envelope["payload"].get("quote_id_sha256") != quote_id
                or envelope["payload"].get("event_ns") != event
                or canonical_json(envelope) != raw):
            raise ValueError("quote receipt binding")
        prior = db.execute(
            """SELECT 1 FROM option_screenshot_dispatch_evidence WHERE quote_sha256=?
               UNION ALL SELECT 1 FROM option_screenshot_quote_receipts WHERE quote_sha256=?""",
            (quote_id, quote_id),
        ).fetchone()
        if prior is not None:
            raise ValueError("quote previously consumed")
        db.execute("INSERT INTO option_screenshot_quote_receipts VALUES (?,?,?,?,?,?,?,?)",
                   (client_id, phase, quote_id, event, decision, expiry, raw, stable_hash(receipt)))

    def _prepare(self, db: sqlite3.Connection, intent: Intent) -> str:
        prior = db.execute(
            "SELECT * FROM option_intents WHERE source_event=?", (intent.event_id,)
        ).fetchone()
        if prior is not None:
            if tuple(prior[k] for k in (
                "call_id", "action", "qty", "limit_cents", "fee_cents",
            )) != (intent.call_id, intent.action, intent.quantity, intent.premium_cents,
                   intent.max_fee_cents_per_contract):
                raise ValueError("event economics conflict")
            return intent.identity
        call = db.execute(
            "SELECT * FROM option_calls WHERE call_id=?", (intent.call_id,)
        ).fetchone()
        if call is None:
            raise ValueError("unregistered call")
        rows = db.execute("SELECT * FROM option_intents").fetchall()
        if any(r["state"] == "UNKNOWN" for r in rows):
            raise ValueError("unknown broker outcome; reconcile before new proposals")
        group = [r for r in rows if r["call_id"] == intent.call_id]
        if intent.buy:
            if any(r["action"] == intent.action for r in group):
                raise ValueError("stage already used")
            if intent.action != "ENTRY" and not any(
                r["action"] == "ENTRY" and r["filled"] > 0 for r in group
            ):
                raise ValueError("initial fill required")
            cost = intent.quantity * intent.unit_cost
            cap = call["budget_cents"] * _BUY_STAGES[intent.action] // 100
            if (cost > cap
                    or cost + sum(self._reserve(r) for r in group) > call["budget_cents"]
                    or cost + sum(self._reserve(r) for r in rows) > self.portfolio_cap_cents):
                raise ValueError("option reservation exceeds cap")
        else:
            # Sell availability excludes all working closing orders.
            purchased = sum(r["filled"] for r in group if r["action"] in _BUY_STAGES)
            sold_or_reserved = sum(
                r["filled"] if r["state"] in _TERMINAL else r["qty"]
                for r in group if r["action"] in _SELL_STAGES
            )
            if intent.quantity > purchased - sold_or_reserved:
                raise ValueError("insufficient confirmed unreserved long inventory")
        db.execute(
            """INSERT INTO option_intents
            (intent_id,source_event,call_id,action,qty,limit_cents,fee_cents)
            VALUES (?,?,?,?,?,?,?)""",
            (intent.identity, intent.event_id, intent.call_id, intent.action,
             intent.quantity, intent.premium_cents, intent.max_fee_cents_per_contract),
        )
        return intent.identity

    def review(self, client_id: str, receipt_ref: str) -> None:
        """Record an independently authenticated operator receipt; no order is sent."""
        _identifier(receipt_ref)
        with self._write() as db:
            if db.execute("SELECT 1 FROM option_intents WHERE state='UNKNOWN'").fetchone():
                raise ValueError("unresolved broker outcome")
            cursor = db.execute(
                "UPDATE option_intents SET state='REVIEWED', review_ref=? "
                "WHERE intent_id=? AND state='PREPARED'", (receipt_ref, client_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("not reviewable")

    def uncertainty(self, client_id: str) -> None:
        """Ambiguous submission/delivery: retain reservations, block new proposals."""
        with self._write() as db:
            cursor = db.execute(
                "UPDATE option_intents SET state='UNKNOWN' WHERE intent_id=? "
                "AND state IN ('REVIEWED','WORKING','PARTIAL')", (client_id,),
            )
            if cursor.rowcount != 1:
                raise ValueError("not reconcilable")

    def observe(self, observation: Observation) -> bool:
        """Reconcile non-regressing cumulative broker evidence for an exact reviewed intent."""
        if observation.account != self.account:
            raise ValueError("foreign account evidence")
        with self._write() as db:
            row = db.execute(
                """SELECT i.*, c.symbol FROM option_intents i JOIN option_calls c
                USING(call_id) WHERE intent_id=?""", (observation.client_id,),
            ).fetchone()
            if row is None or row["state"] == "PREPARED":
                raise ValueError("unknown or unreviewed intent")
            expected = (row["symbol"], "buy" if row["action"] in _BUY_STAGES else "sell",
                        row["qty"], row["limit_cents"])
            if expected != (observation.symbol, observation.side, observation.quantity,
                            observation.limit_cents):
                raise ValueError("order economics mismatch")
            if row["broker_id"] not in (None, observation.broker_id):
                raise ValueError("broker identity conflict")
            old_receipt = db.execute(
                "SELECT * FROM option_observations WHERE evidence_ref=?",
                (observation.evidence_ref,),
            ).fetchone()
            if old_receipt is not None:
                if tuple(old_receipt[k] for k in ("intent_id", "state", "filled", "broker_id")) != (
                    observation.client_id, observation.state, observation.filled,
                    observation.broker_id,
                ):
                    raise ValueError("evidence identity conflict")
                return False
            if observation.filled < row["filled"] or (
                row["state"] in _TERMINAL
                and (observation.state, observation.filled) != (row["state"], row["filled"])
            ):
                raise ValueError("regressive or conflicting terminal evidence; review required")
            db.execute(
                "INSERT INTO option_observations(intent_id,evidence_ref,state,filled,broker_id) "
                "VALUES (?,?,?,?,?)",
                (observation.client_id, observation.evidence_ref, observation.state,
                 observation.filled, observation.broker_id),
            )
            db.execute(
                "UPDATE option_intents SET state=?,filled=?,broker_id=? WHERE intent_id=?",
                (observation.state, observation.filled, observation.broker_id, observation.client_id),
            )
        return True

    def expire_unclaimed_screenshots(self, *, now_ns: int | None = None) -> int:
        """Release only expired, never-dispatched reservations; retain identity.

        A claimed/UNKNOWN order is never released by a local timeout. This
        operation serializes with claim_dispatch on the same ledger.
        """
        clock = time.time_ns() if now_ns is None else now_ns
        if type(clock) is not int or not 0 < clock < 2**63:
            raise ValueError("invalid expiry clock")
        with self._write() as db:
            result = db.execute(
                """UPDATE option_intents SET state='EXPIRED'
                WHERE state IN ('PREPARED','REVIEWED') AND broker_id IS NULL AND filled=0
                AND intent_id IN (SELECT intent_id FROM option_screenshot_bindings
                                  WHERE source_deadline_ns<=?)
                AND intent_id NOT IN (SELECT intent_id FROM option_dispatch_claims)""", (clock,),
            )
            return result.rowcount

    def summary(self) -> dict[str, int]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM option_intents").fetchall()
        return {
            "intents": len(rows),
            "reserved_cents": sum(self._reserve(r) for r in rows),
            "unknown": sum(r["state"] == "UNKNOWN" for r in rows),
            "terminal": sum(r["state"] in _TERMINAL for r in rows),
        }

    @staticmethod
    def _execution_rows(db: sqlite3.Connection) -> tuple[dict[str, object], ...]:
        rows = tuple(dict(row) for row in db.execute(
            """SELECT i.*, c.symbol FROM option_intents i JOIN option_calls c
            USING(call_id) ORDER BY i.intent_id"""
        ))
        bindings = {row["intent_id"]: dict(row) for row in db.execute(
            "SELECT * FROM option_screenshot_bindings"
        )}
        receipts: dict[tuple[str, str], dict[str, object]] = {}
        for receipt in db.execute("SELECT * FROM option_screenshot_quote_receipts"):
            data = {k: receipt[k] for k in ("quote_sha256", "event_ns", "decision_ns",
                                            "expires_ns", "envelope_json")}
            if stable_hash(data) != receipt["receipt_sha256"]:
                raise ValueError("quote receipt integrity mismatch")
            receipts[(receipt["intent_id"], receipt["phase"])] = data
        for row in rows:
            for phase in ("RESERVATION", "DISPATCH"):
                receipt_data = receipts.get((str(row["intent_id"]), phase))
                if receipt_data is not None:
                    row["screenshot_"+phase.lower()+"_quote"] = receipt_data
            if row["intent_id"] in bindings:
                row["screenshot_binding"] = bindings[row["intent_id"]]
        return rows

    @staticmethod
    def _history(db: sqlite3.Connection) -> tuple[str, int]:
        row = db.execute("SELECT * FROM option_opening_history WHERE singleton=1").fetchone()
        if row is None:
            return stable_hash(()), 0
        return str(row["history_sha256"]), int(row["count"])

    def history_pin(self) -> tuple[str, int]:
        with closing(self._connect()) as db:
            return self._history(db)

    def pin_opening_history(self, digest: str, count: int) -> None:
        """Only after externally verified signed approval; immutable across dispatches."""
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or type(count) is not int or not 0 < count < 500:
            raise ValueError("invalid opening history pin")
        with self._write() as db:
            prior = db.execute("SELECT * FROM option_opening_history WHERE singleton=1").fetchone()
            if prior is not None:
                if self._history(db) != (digest, count):
                    raise ValueError("opening history pin immutable")
                return
            if (db.execute("SELECT 1 FROM option_dispatch_claims").fetchone()
                    or db.execute(
                        "SELECT 1 FROM option_intents WHERE broker_id IS NOT NULL",
                    ).fetchone()):
                raise ValueError("opening history cannot be changed after execution")
            db.execute("INSERT INTO option_opening_history VALUES (1,?,?)", (digest, count))

    def execution_view(self) -> tuple[tuple[dict[str, object], ...], str]:
        """Return a stable exact intent roster and commitment, not authority."""
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            rows = self._execution_rows(db)
            history = self._history(db)
        return rows, stable_hash((self.account, self.portfolio_cap_cents, history, rows))

    def claim_dispatch(
        self, client_id: str, operation: str, book_sha256: str, permit_sha256: str,
        *, screenshot_quote_sha256: str | None = None,
        screenshot_quote_receipt: dict[str, object] | None = None,
    ) -> None:
        """Persist ambiguity BEFORE transport. A claimed operation is never retried."""
        if operation not in ("SUBMIT", "CANCEL"):
            raise ValueError("unsupported dispatch operation")
        if any(not re.fullmatch(r"[a-f0-9]{64}", x)
               for x in (book_sha256, permit_sha256)):
            raise ValueError("invalid dispatch commitment")
        with self._write() as db:
            rows = self._execution_rows(db)
            history = self._history(db)
            if stable_hash((self.account, self.portfolio_cap_cents, history, rows)) != book_sha256:
                raise ValueError("ledger changed since review")
            if any(row["state"] == "UNKNOWN" for row in rows):
                raise ValueError("unresolved broker outcome")
            eligible = ("REVIEWED",) if operation == "SUBMIT" else ("WORKING", "PARTIAL")
            row = next((row for row in rows if row["intent_id"] == client_id), None)
            if row is None or row["state"] not in eligible:
                raise ValueError("dispatch state refused")
            if db.execute(
                "SELECT 1 FROM option_dispatch_claims WHERE intent_id=? AND operation=?",
                (client_id, operation),
            ).fetchone():
                raise ValueError("dispatch already claimed")
            tagged = "screenshot_binding" in row and operation == "SUBMIT"
            if tagged != (screenshot_quote_sha256 is not None) or tagged != (
                    screenshot_quote_receipt is not None):
                raise ValueError("screenshot dispatch proof required only for tagged submission")
            if screenshot_quote_sha256 is not None:
                if not re.fullmatch(r"[a-f0-9]{64}", screenshot_quote_sha256):
                    raise ValueError("invalid screenshot quote commitment")
                if (screenshot_quote_receipt is None
                        or screenshot_quote_receipt["quote_sha256"] != screenshot_quote_sha256):
                    raise ValueError("dispatch quote receipt mismatch")
                binding = row["screenshot_binding"]
                if not isinstance(binding, dict):
                    raise ValueError("missing screenshot binding")
                self._record_quote(db, client_id, "DISPATCH", screenshot_quote_receipt,
                                   int(binding["source_deadline_ns"]))
                db.execute("INSERT INTO option_screenshot_dispatch_evidence VALUES (?,?)",
                           (client_id, screenshot_quote_sha256))
            db.execute("INSERT OR IGNORE INTO option_opening_history VALUES (1,?,?)", history)
            db.execute("INSERT INTO option_dispatch_claims VALUES (?,?,?)",
                       (client_id, operation, permit_sha256))
            db.execute("UPDATE option_intents SET state='UNKNOWN' WHERE intent_id=?",
                       (client_id,))


