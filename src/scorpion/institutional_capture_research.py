"""Bridge pinned, dual-reviewed capture archives into point-in-time research.

Review time is a separate availability constraint. A capture is not a trusted
timestamp or a vendor authentication. Results never authorize a trade or release.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

from .institutional_book import BookEvent
from .institutional_capture_spool import _object, _scan
from .institutional_evidence_atlas import Window, analyze_windows
from .institutional_execution_twin import Scenario, evaluate
from .institutional_flow import Print, Quote
from .market_asset_memory import _connect
from .provenance import stable_hash


def _read_reviewed(
    path: Path, policy: dict[str, Any], pin: str, expected: str, as_of_ns: int,
) -> tuple[dict[str, Any], tuple[Print, ...], tuple[Quote, ...], tuple[BookEvent, ...]]:
    """Use the same SQLite snapshot to verify signed chain and read normalized rows.

    The effective knowledge clock is max(original receipt, reviewer availability).
    Multiple revisions admitted together cannot be made artificially sequential;
    downstream code must abstain or reject ambiguity.
    """
    prints: list[Print] = []
    quotes: list[Quote] = []
    books: list[BookEvent] = []
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        admission = _scan(db, policy, pin, expected, as_of_ns).report()
        for (raw,) in db.execute("SELECT payload FROM capture_segments ORDER BY seq"):
            envelope = _object(raw)
            reviewed_ns = envelope["review"]["reviewed_ns"]
            for row in envelope["segment"]["records"]:
                data = row["data"]
                available = max(data["known_ns"], reviewed_ns)
                if row["kind"] == "PRINT":
                    prints.append(replace(Print(**data), known_ns=available))
                elif row["kind"] == "QUOTE":
                    quotes.append(replace(Quote(**data), known_ns=available))
                elif row["kind"] == "BOOK":
                    books.append(replace(BookEvent(**data), known_ns=available))
                else:
                    raise ValueError("unknown reviewed event")
    return admission, tuple(prints), tuple(quotes), tuple(books)


def atlas(path: Path, policy: dict[str, Any], pin: str, expected: str, *,
          as_of_ns: int, windows: tuple[Window, ...], venue_map: dict[str, str],
          quote_age_ns: int, report_delay_ns: int) -> dict[str, Any]:
    """Return private derivation receipt with a replayable institutional atlas."""
    if any(w.instrument != policy["instrument"] for w in windows):
        raise ValueError("capture atlas instrument scope")
    admission, prints, quotes, _ = _read_reviewed(path, policy, pin, expected, as_of_ns)
    # Entitled means declared by the policy, not verified. Historical replay is
    # the conservative classification even when supplied clocks are prospective.
    data_class = ("SYNTHETIC" if policy["data_class"] == "SYNTHETIC"
                  else "DECLARED_HISTORICAL")
    result = analyze_windows(windows, prints, quotes, venue_map=venue_map,
                             as_of_ns=as_of_ns, quote_age_ns=quote_age_ns,
                             report_delay_ns=report_delay_ns, data_class=data_class)
    receipt = {"schema": "scorpion.capture-atlas-derivation.v1", "authority": "RESEARCH_ONLY",
               "as_of_ns": as_of_ns, "capture_head": expected, "policy_sha256": pin,
               "capture_report_sha256": admission["report_sha256"],
               "recipe_sha256": stable_hash((windows, venue_map, quote_age_ns, report_delay_ns)),
               "availability": "MAX_DECLARED_RECEIPT_AND_REVIEW",
               "atlas": result, "vendor_authenticity_verified": False,
               "authorizes_orders": False, "authorizes_model_promotion": False,
               "authorizes_redistribution": False}
    return {**receipt, "report_sha256": stable_hash(receipt)}


def twin(path: Path, policy: dict[str, Any], pin: str, expected: str, *,
         scenario: Scenario, as_of_ns: int) -> dict[str, Any]:
    if (scenario.instrument, scenario.stream) != (policy["instrument"], policy["stream"]):
        raise ValueError("capture twin scope")
    admission, _, _, books = _read_reviewed(path, policy, pin, expected, as_of_ns)
    return _twin_from_reviewed(admission, books, policy, pin, expected, scenario, as_of_ns)


def _twin_from_reviewed(admission: dict[str, Any], books: tuple[BookEvent, ...],
                        policy: dict[str, Any], pin: str, expected: str,
                        scenario: Scenario, as_of_ns: int) -> dict[str, Any]:
    if (scenario.instrument, scenario.stream) != (policy["instrument"], policy["stream"]):
        raise ValueError("capture twin scope")
    result = evaluate(scenario, books, as_of_ns=as_of_ns)
    receipt = {"schema": "scorpion.capture-twin-derivation.v1", "authority": "RESEARCH_ONLY",
               "as_of_ns": as_of_ns, "capture_head": expected, "policy_sha256": pin,
               "capture_report_sha256": admission["report_sha256"],
               "availability": "MAX_DECLARED_RECEIPT_AND_REVIEW",
               "data_class": policy["data_class"], "scenario_sha256": stable_hash(scenario),
               "result": result, "vendor_authenticity_verified": False,
               "authorizes_orders": False, "authorizes_model_promotion": False,
               "authorizes_redistribution": False}
    return {**receipt, "report_sha256": stable_hash(receipt)}
