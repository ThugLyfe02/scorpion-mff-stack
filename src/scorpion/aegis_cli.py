"""Offline Aegis commands."""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from .provenance import canonical_json


def register_aegis(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    arena = sub.add_parser("aegis-arena")
    for name in ("plan", "tape", "out"):
        arena.add_argument("--"+name, type=Path, required=True)
    for name in ("plan-sha256", "tape-sha256", "as-of"):
        arena.add_argument("--"+name, required=True)


def run_aegis(args: argparse.Namespace) -> int | None:
    if args.command != "aegis-arena":
        return None
    from .aegis_arena import run_arena
    from .paper_artifact_io import publish_private_artifact

    try:
        report = run_arena(args.plan, args.plan_sha256, args.tape, args.tape_sha256,
                           datetime.fromisoformat(args.as_of))
        raw = canonical_json(report)
        publish_private_artifact(args.out, raw.encode())
        print(raw)
        return 0
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(canonical_json({"ok": False, "reason": type(exc).__name__,
                              "authorizes_orders": False}))
        return 1
