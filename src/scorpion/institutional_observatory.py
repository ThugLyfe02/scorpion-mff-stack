"""Private, pinned, reproducible institutional market observatory, research-only.

No trades or execution authority. Keep named and anonymous evidence disjoint.
Raw provider records are not decoded here; review normalization and entitlements
before feeding this tool. All pins are operator-provided, not source attestations.
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .execution_meta_labels import _fields
from .institutional_book import BookEvent, replay
from .institutional_cross_asset import Observation, lag_diagnostic
from .institutional_dynamics import GreekScenario, Hawkes, ShortVolume, regime_alert
from .institutional_evidence_vault import _read
from .institutional_filings import (
    MAX_NS,
    Filing,
    OwnershipNotice,
    filing_from_dict,
    ownership_history,
    parse_13f,
    parse_form4,
    snapshots,
)
from .institutional_flow import NS_SECOND, Print, Quote, classify, metrics, sweep_candidates
from .market_intelligence_assets import digest, integer, pinned
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

SCHEMA = "scorpion.institutional-observatory.v1"
AUTHORITY = "RESEARCH_ONLY"


def _list(value: Any, bound: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > bound:
        raise ValueError("bounded roster required")
    return value


def analyze(manifest: dict[str, Any], *, as_of_ns: int, source_pin: str) -> dict[str, Any]:
    """Run all branches against a single knowledge cutoff; no additive authority."""
    _fields(manifest, {"schema", "authority", "data_class", "venue_map", "quotes", "prints",
                       "books", "filings", "ownership_notices", "short_volume", "hawkes",
                       "greek_scenarios",
                       "regime_values", "cross_asset", "policy"})
    if (manifest["schema"], manifest["authority"]) != (SCHEMA, AUTHORITY):
        raise ValueError("observatory scope")
    if manifest["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("data classification")
    digest(source_pin)
    integer(as_of_ns, 1, MAX_NS)
    policy = manifest["policy"]
    _fields(policy, {"quote_age_ns", "report_delay_ns", "windows_ns", "block_shares",
                     "block_notional_usd", "burst_ns", "burst_min_venues", "replenishment_ns",
                     "regime_center", "regime_allowance", "regime_threshold"})
    prints = tuple(Print(**row) for row in _list(manifest["prints"], 100_000))
    quotes = tuple(Quote(**row) for row in _list(manifest["quotes"], 100_000))
    books = tuple(BookEvent(**row) for row in _list(manifest["books"], 100_000))
    filings = tuple(filing_from_dict(row) for row in _list(manifest["filings"], 2048))
    classified = classify(prints, quotes, venue_map=manifest["venue_map"], as_of_ns=as_of_ns,
                          max_quote_age_ns=policy["quote_age_ns"],
                          max_report_delay_ns=policy["report_delay_ns"])
    flow = metrics(classified, as_of_ns=as_of_ns, windows_ns=tuple(policy["windows_ns"]),
                   block_shares=policy["block_shares"],
                   block_notional_usd=policy["block_notional_usd"])
    bursts = sweep_candidates(classified, interval_ns=policy["burst_ns"],
                              min_venues=policy["burst_min_venues"])
    book_views = replay(books, as_of_ns=as_of_ns, replenishment_ns=policy["replenishment_ns"])
    named = snapshots(filings, as_of_ns=as_of_ns)
    notices = ownership_history(tuple(OwnershipNotice(**row) for row in
                                      _list(manifest["ownership_notices"], 20_000)),
                                as_of_ns=as_of_ns)
    short = []
    for row in _list(manifest["short_volume"], 20_000):
        value = ShortVolume(**row).report(as_of_ns)
        if value is not None:
            short.append(value)
    # Hawkes evaluated on eligible *original* receipt times, not revised/later event times.
    # It measures observed arrival dynamics, not latent exchange-order intensity.
    hawkes_report = None
    if manifest["hawkes"] is not None:
        spec = manifest["hawkes"]
        _fields(spec, {"instrument", "venues", "mu", "alpha", "beta"})
        model = Hawkes(tuple(spec["venues"]), tuple(spec["mu"]),
                       tuple(tuple(r) for r in spec["alpha"]),
                       tuple(tuple(r) for r in spec["beta"]))
        for row in classified:
            if (row.trade.instrument == spec["instrument"] and row.trade.venue in model.venues
                    and row.trade.revision == 0 and row.reason not in (
                        "REPORTING_DELAY", "CONDITION_EXCLUDED", "VENUE_UNKNOWN")):
                model.update(row.trade.venue, row.trade.known_ns)
        hawkes_report = {"instrument": spec["instrument"], **model.report(as_of_ns),
                         "clock": "DECLARED_KNOWLEDGE_TIME"}
    greeks = [GreekScenario(**row).evaluate() for row in _list(manifest["greek_scenarios"], 100)]
    # Regime observations must carry their own knowledge time; no future samples.
    values = []
    last = 0
    for row in _list(manifest["regime_values"], 100_000):
        _fields(row, {"known_ns", "value"})
        known = integer(row["known_ns"], 1, MAX_NS)
        if known <= last:
            raise ValueError("regime clock order")
        last = known
        if known <= as_of_ns:
            values.append(row["value"])
    regime = regime_alert(tuple(values), center=policy["regime_center"],
                          allowance=policy["regime_allowance"], threshold=policy["regime_threshold"])
    lag_reports = []
    for spec in _list(manifest["cross_asset"], 32):
        _fields(spec, {"lead", "lagged", "split_ns", "interval_ns", "lag_steps", "embargo_ns"})
        lag_reports.append(lag_diagnostic(
            tuple(Observation(**x) for x in _list(spec["lead"], 50_000)),
            tuple(Observation(**x) for x in _list(spec["lagged"], 50_000)),
            as_of_ns=as_of_ns, split_ns=spec["split_ns"], interval_ns=spec["interval_ns"],
            lag_steps=spec["lag_steps"], embargo_ns=spec["embargo_ns"]))
    report = {"schema": "scorpion.institutional-observatory-report.v1", "authority": AUTHORITY,
              "as_of_ns": as_of_ns, "input_sha256": source_pin,
              "canonical_input_sha256": stable_hash(manifest), "data_class": manifest["data_class"],
              "visible_evidence_sha256": stable_hash({
                  "prints": sorted((t for t in prints if t.known_ns <= as_of_ns),
                                   key=lambda t: (t.identity, t.revision)),
                  "quotes": sorted((q for q in quotes if q.known_ns <= as_of_ns), key=stable_hash),
                  "books": tuple(b for b in books if b.known_ns <= as_of_ns),
                  "filings": named["input_sha256"], "ownership_notices": notices, "short": short,
              }),
              "named_filing_evidence": named, "named_ownership_notice_history": notices,
              "anonymous_flow_evidence": flow,
              "options_burst_candidates": bursts, "visible_book_evidence": book_views,
              "short_volume_evidence": short, "arrival_model": hawkes_report,
              "dealer_scenarios": greeks, "regime_diagnostics": regime,
              "cross_asset_diagnostics": lag_reports,
              "visible_trade_count": len(classified),
              "source_authenticity_verified": False, "entitlements_verified": False,
              "coverage_complete": False, "parent_orders_verified": False,
              "named_intraday_attribution_verified": False, "certifies_performance": False,
              "authorizes_orders": False, "authorizes_model_promotion": False,
              "authorizes_data_redistribution": False}
    return {**report, "report_sha256": stable_hash(report)}


def evidence_claim(report: dict[str, Any], *, feature_start_ns: int,
                   leakage_group: str) -> dict[str, Any]:
    """Bridge to market_research_frontier's DECLARED source identities.

    One report hash per research observation. A caller must choose correlated
    windows' common leakage group and supply independently elapsed outcome labels.
    """
    from .market_intelligence_assets import opaque

    if (report.get("schema"), report.get("authority")) != (
        "scorpion.institutional-observatory-report.v1", AUTHORITY,
    ):
        raise ValueError("observatory report scope")
    pin = digest(report.get("report_sha256"))
    if stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != pin:
        raise ValueError("report integrity")
    if any(report.get(k) is not False for k in (
        "source_authenticity_verified", "entitlements_verified", "coverage_complete",
        "parent_orders_verified", "named_intraday_attribution_verified", "certifies_performance",
        "authorizes_orders", "authorizes_model_promotion", "authorizes_data_redistribution",
    )):
        raise ValueError("report authority")
    start = integer(feature_start_ns, 1, report["as_of_ns"])
    # Use floor for feature start, ceil for knowledge; avoid rounding look-ahead.
    return {"source_event_sha256": digest(report["visible_evidence_sha256"]),
            "source_record_sha256": pin, "leakage_group": opaque(leakage_group),
            "feature_start_ms": start//1_000_000,
            "known_ms": (report["as_of_ns"]+999_999)//1_000_000,
            "source_authenticity_verified": False, "authorizes_orders": False}


def default_policy() -> dict[str, Any]:
    return {"quote_age_ns": NS_SECOND, "report_delay_ns": 2*NS_SECOND,
            "windows_ns": [900*NS_SECOND, 86400*NS_SECOND, 5*86400*NS_SECOND],
            "block_shares": 10_000, "block_notional_usd": 200_000,
            "burst_ns": 10_000_000, "burst_min_venues": 4, "replenishment_ns": 100_000,
            "regime_center": 0, "regime_allowance": 1, "regime_threshold": 10}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("analyze")
    report.add_argument("--manifest", type=Path, required=True)
    report.add_argument("--sha256", required=True)
    report.add_argument("--as-of-ns", type=int, required=True)
    filing = sub.add_parser("normalize-13f")
    filing.add_argument("--xml", type=Path, required=True)
    filing.add_argument("--sha256", required=True)
    filing.add_argument("--metadata", type=Path, required=True)
    filing.add_argument("--metadata-sha256", required=True)
    filing.add_argument("--value-unit", choices=("USD", "THOUSAND_USD"), required=True)
    form4 = sub.add_parser("normalize-form4")
    form4.add_argument("--xml", type=Path, required=True)
    form4.add_argument("--sha256", required=True)
    for command in (report, filing, form4):
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result: dict[str, Any]
        if args.command == "analyze":
            result = analyze(pinned(args.manifest, args.sha256, 64 << 20),
                             as_of_ns=args.as_of_ns, source_pin=args.sha256)
        else:
            raw = _read(args.xml, 16 << 20, private=True)
            if hashlib.sha256(raw).hexdigest() != digest(args.sha256):
                raise ValueError("SEC source pin mismatch")
            if args.command == "normalize-13f":
                meta = pinned(args.metadata, args.metadata_sha256, 32768)
                _fields(meta, {"accession", "manager", "form", "period", "accepted_ns", "known_ns",
                               "completeness", "supersedes"})
                item = Filing(**meta, source_sha256=args.sha256,
                              holdings=parse_13f(raw, value_unit=args.value_unit))
                result = asdict(item)
            else:
                result = {**parse_form4(raw), "source_sha256": args.sha256}
        publish_private_artifact(args.out, canonical_json(result).encode(), limit=32 << 20)
        print(canonical_json({"status": "INSTITUTIONAL_RESEARCH_WRITTEN",
                              "sha256": stable_hash(result), "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"INSTITUTIONAL_RESEARCH_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
