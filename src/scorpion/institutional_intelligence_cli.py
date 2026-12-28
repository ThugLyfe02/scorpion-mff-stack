"""Private pinned-input entry points for institutional research assets."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .execution_meta_labels import _fields
from .institutional_asset_journal import append, export, initialize, neighbors, verify
from .institutional_benchmark import Forecast, Outcome, validate_plan
from .institutional_benchmark import evaluate as benchmark
from .institutional_book import BookEvent
from .institutional_contagion_atlas import Edge
from .institutional_contagion_atlas import analyze as contagion
from .institutional_cross_asset import Observation
from .institutional_evidence_atlas import Window, analyze_windows
from .institutional_execution_twin import Scenario
from .institutional_execution_twin import evaluate as twin
from .institutional_flow import Print, Quote
from .market_asset_memory import GENESIS
from .market_intelligence_assets import pinned
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash


def _scope(manifest: dict[str, Any], schema: str) -> None:
    if (manifest.get("schema"), manifest.get("authority")) != (schema, "RESEARCH_ONLY"):
        raise ValueError("research manifest scope")


def atlas_manifest(manifest: dict[str, Any], as_of: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "data_class", "windows", "prints", "quotes",
                       "venue_map", "quote_age_ns", "report_delay_ns"})
    _scope(manifest, "scorpion.institutional-evidence-atlas-input.v1")
    return analyze_windows(tuple(Window(**r) for r in manifest["windows"]),
                           tuple(Print(**r) for r in manifest["prints"]),
                           tuple(Quote(**r) for r in manifest["quotes"]),
                           venue_map=manifest["venue_map"], as_of_ns=as_of,
                           quote_age_ns=manifest["quote_age_ns"],
                           report_delay_ns=manifest["report_delay_ns"],
                           data_class=manifest["data_class"])


def twin_manifest(manifest: dict[str, Any], as_of: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "data_class", "scenarios", "events"})
    _scope(manifest, "scorpion.institutional-execution-twin-input.v1")
    if manifest["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("data class")
    scenarios = tuple(Scenario(**r) for r in manifest["scenarios"])
    events = tuple(BookEvent(**r) for r in manifest["events"])
    if not 1 <= len(scenarios) <= 128 or len({s.identity for s in scenarios}) != len(scenarios):
        raise ValueError("scenario roster")
    if len(events) > 100_000 or len(scenarios)*len(events) > 1_000_000:
        raise ValueError("scenario replay workload bound")
    stream_set = {(s.stream, s.instrument) for s in scenarios}
    if any((e.stream, e.instrument) not in stream_set for e in events):
        raise ValueError("foreign event stream")
    rows = [twin(s, tuple(e for e in events if (e.stream, e.instrument) == (s.stream, s.instrument)),
                 as_of_ns=as_of) for s in scenarios]
    report = {"schema": "scorpion.institutional-execution-twin-report.v1",
              "authority": "RESEARCH_ONLY", "data_class": manifest["data_class"], "as_of_ns": as_of,
              "rows": rows, "actual_fills_verified": False, "authorizes_orders": False}
    return {**report, "report_sha256": stable_hash(report)}


def contagion_manifest(manifest: dict[str, Any], as_of: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "data_class", "edges", "series", "declared_freeze_ns",
                       "split_ns", "interval_ns", "embargo_ns"})
    _scope(manifest, "scorpion.institutional-contagion-input.v1")
    if manifest["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("data class")
    result = contagion(tuple(Edge(**r) for r in manifest["edges"]),
                       {k: tuple(Observation(**o) for o in v) for k, v in manifest["series"].items()},
                       declared_freeze_ns=manifest["declared_freeze_ns"],
                       split_ns=manifest["split_ns"],
                       as_of_ns=as_of, interval_ns=manifest["interval_ns"],
                       embargo_ns=manifest["embargo_ns"])
    result = {k: v for k, v in result.items() if k != "report_sha256"}
    result["data_class"] = manifest["data_class"]
    return {**result, "report_sha256": stable_hash(result)}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    init, check, register = (sub.add_parser(x) for x in ("init", "verify", "register"))
    atlas, replay, lag, score = (sub.add_parser(x) for x in
                                 ("atlas", "twin", "contagion", "benchmark"))
    recover, lookup = sub.add_parser("export"), sub.add_parser("neighbors")
    recover.add_argument("--sequence", type=int, required=True)
    lookup.add_argument("--query", type=Path, required=True)
    lookup.add_argument("--query-sha256", required=True)
    lookup.add_argument("--window", required=True)
    lookup.add_argument("--top-k", type=int, default=10)
    for command in (init, check, register, atlas, score, recover, lookup):
        command.add_argument("--journal", type=Path, required=True)
    for command in (check, register, atlas, score, recover, lookup):
        command.add_argument("--expected-head", required=True)
    for command in (register, score):
        command.add_argument("--plan", type=Path, required=True)
        command.add_argument("--plan-sha256", required=True)
    for command in (atlas, replay, lag):
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--manifest-sha256", required=True)
    for command in (recover, lookup):
        command.add_argument("--out", type=Path, required=True)
    for command in (atlas, replay, lag, score):
        command.add_argument("--as-of-ns", type=int, required=True)
        command.add_argument("--out", type=Path, required=True)
    for label in ("forecasts", "outcomes"):
        score.add_argument("--"+label, type=Path, required=True)
        score.add_argument("--"+label+"-sha256", required=True)
    args = p.parse_args()
    try:
        if args.command == "init":
            initialize(args.journal)
            out = {"head": GENESIS}
        elif args.command == "verify":
            out = verify(args.journal, args.expected_head)
        elif args.command in ("export", "neighbors"):
            if args.command == "export":
                result = export(args.journal, args.expected_head, args.sequence)
            else:
                result = neighbors(args.journal, args.expected_head,
                                   pinned(args.query, args.query_sha256, 16 << 20),
                                   window=args.window, top_k=args.top_k)
            publish_private_artifact(args.out, canonical_json(result).encode(), limit=16 << 20)
            out = {"sha256": stable_hash(result)}
        elif args.command == "register":
            plan = pinned(args.plan, args.plan_sha256, 4 << 20)
            validate_plan(plan)
            out = {"head": append(args.journal, args.expected_head, plan)}
        else:
            if args.command == "benchmark":
                plan = pinned(args.plan, args.plan_sha256, 4 << 20)
                f = pinned(args.forecasts, args.forecasts_sha256, 16 << 20)
                o = pinned(args.outcomes, args.outcomes_sha256, 4 << 20)
                _fields(f, {"schema", "authority", "rows"})
                _fields(o, {"schema", "authority", "rows"})
                _scope(f, "scorpion.institutional-benchmark-forecasts.v1")
                _scope(o, "scorpion.institutional-benchmark-outcomes.v1")
                result = benchmark(plan, tuple(Forecast(**r) for r in f["rows"]),
                                   tuple(Outcome(**r) for r in o["rows"]), as_of_ns=args.as_of_ns)
            else:
                manifest = pinned(args.manifest, args.manifest_sha256, 64 << 20)
                fn = {"atlas": atlas_manifest, "twin": twin_manifest,
                      "contagion": contagion_manifest}[
                    args.command]
                result = fn(manifest, args.as_of_ns)
            # Durable append first: if private publication fails, recover
            # journal head/report under operator review; do not retry evaluation.
            out = {"report_sha256": result["report_sha256"]}
            if args.command in ("atlas", "benchmark"):
                out["head"] = append(args.journal, args.expected_head, result)
            try:
                publish_private_artifact(args.out, canonical_json(result).encode(), limit=16 << 20)
            except Exception:
                print(canonical_json({**out, "status": "PUBLICATION_FAILED",
                                      "authorizes_orders": False}))
                return 1
        print(canonical_json({**out, "status": "RESEARCH_COMPLETE", "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"INSTITUTIONAL_ASSET_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
