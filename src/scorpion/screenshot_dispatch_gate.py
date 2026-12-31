"""Fail-closed final screenshot PAPER submission gate.

The journal head is bound to the independently signed ledger view. A fresh
quote is read only after slower broker checks. Holding the journal write lock
serializes quarantine with claim/submission; it cannot retract in-flight I/O.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import institutional_integrity as integrity
from .execution_meta_labels import _fields
from .institutional_asset_journal import _scan
from .institutional_filings import MAX_NS
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer
from .screenshot_broker_review import occ
from .screenshot_quote_guard import QuoteReceipt, validate_refresh


@dataclass(frozen=True, slots=True)
class FreshProof:
    quote_sha256: str
    expires_ns: int
    clock_ns: Callable[[], int]
    receipt: QuoteReceipt

    def require_fresh(self) -> None:
        if integer(self.clock_ns(), 1, MAX_NS) >= self.expires_ns:
            raise ValueError("final screenshot quote expired")


class ScreenshotDispatchGate:
    def __init__(
        self, journal: Path, quote_reader: Callable[[], dict[str, Any]], *,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.journal = journal
        self.quote_reader = quote_reader
        self.clock_ns = clock_ns

    @contextmanager
    def prove(self, row: dict[str, object]) -> Iterator[FreshProof]:
        binding = row.get("screenshot_binding")
        if not isinstance(binding, dict) or row.get("action") != "ENTRY":
            raise ValueError("tagged screenshot entry required")
        _fields(binding, {"intent_id", "evidence_sha256", "journal_head",
                          "review_sha256", "source_deadline_ns"})
        digest(binding["review_sha256"])
        if binding["intent_id"] != row["intent_id"]:
            raise ValueError("screenshot binding identity mismatch")
        with closing(_connect(self.journal)) as db, db:
            # No network call to the quote service while locked: reader must be
            # a bounded local snapshot of an independently running signer.
            db.execute("BEGIN IMMEDIATE")
            _, _, registry = _scan(db, digest(binding["journal_head"]))
            pin = digest(binding["evidence_sha256"])
            policy = registry.screenshot_policy
            report = registry.screenshot_results.get(pin)
            if (policy is None or policy["data_class"] != "DECLARED_EXTERNAL_PAPER"
                    or report is None or report["candidate"] is None):
                raise ValueError("external screenshot evidence missing")
            candidate = report["candidate"]
            blocked = integrity.blocked(registry)
            if pin in blocked or candidate["intent_id"] in blocked:
                raise ValueError("screenshot evidence quarantined")
            deadline = min(policy["expires_ns"], report["source_ns"]+policy["max_source_age_ns"])
            if deadline != binding["source_deadline_ns"]:
                raise ValueError("source deadline binding")
            qty = integer(row["qty"], 1, candidate["quantity"])
            limit = integer(row["limit_cents"], 1, 10**8)*10_000
            fee = integer(row["fee_cents"], 0, 1000)*10_000
            if (row["source_event"] != candidate["intent_id"]
                    or row["call_id"] != "entry-"+report["message_id"]
                    or row["symbol"] != occ(candidate["contract_key"])
                    or limit > candidate["limit_microusd"]
                    or qty*(100*limit+fee) > policy["max_debit_microusd"]):
                raise ValueError("reserved economics differ from screenshot candidate")
            earlier = row.get("screenshot_reservation_quote")
            excluded = set(registry.screenshot_quotes) | blocked
            after = report["as_of_ns"]
            if earlier is not None:
                if not isinstance(earlier, dict):
                    raise ValueError("invalid reservation quote binding")
                excluded.add(digest(earlier["quote_sha256"]))
                after = integer(earlier["event_ns"], after, MAX_NS)
            envelope = self.quote_reader()
            clock = integer(self.clock_ns(), registry.last_clock, MAX_NS)
            receipt = validate_refresh(
                policy, report, envelope, clock_ns=clock, minimum_size=qty,
                limit_microusd=limit, excluded_quotes=excluded, after_ns=after,
            )
            yield FreshProof(receipt.quote_sha256, receipt.expires_ns, self.clock_ns, receipt)
