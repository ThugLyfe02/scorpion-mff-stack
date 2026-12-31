"""Operator-controlled independent witness and producer services."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .ledger import Lake
from .witness import (
    Journal,
    client_poll,
    export_public,
    generate_key,
    publish_witnessed_inventory,
    read_message,
    read_private,
    read_public,
    verify_against_lake,
    witness_poll,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-key")
    create.add_argument("--private", type=Path, required=True)
    public = sub.add_parser("public-key")
    public.add_argument("--private", type=Path, required=True)
    public.add_argument("--destination", type=Path, required=True)
    for role in ("producer", "witness", "verify-journal", "evidence-room"):
        cmd = sub.add_parser(role)
        cmd.add_argument("--journal", type=Path, required=True)
        cmd.add_argument("--stream", required=True)
        cmd.add_argument("--producer-public", type=Path, required=True)
        cmd.add_argument("--witness-public", type=Path, required=True)
        if role == "evidence-room":
            cmd.add_argument("--lake", type=Path, required=True)
            cmd.add_argument("--destination", type=Path, required=True)
            continue
        if role == "verify-journal":
            cmd.add_argument("--retained-receipt")
            continue
        cmd.add_argument("--private", type=Path, required=True)
        cmd.add_argument("--spool", type=Path, required=True)
        cmd.add_argument("--stop-file", type=Path, required=True)
        cmd.add_argument("--iterations", type=int, default=1)
        cmd.add_argument("--interval", type=float, default=2.0)
        if role == "producer":
            cmd.add_argument("--lake", type=Path, required=True)
            cmd.add_argument("--limit", type=int, default=2000)
    verify = sub.add_parser("verify-receipt")
    verify.add_argument("--lake", type=Path, required=True)
    verify.add_argument("--receipt", type=Path, required=True)
    verify.add_argument("--stream", required=True)
    verify.add_argument("--witness-public", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "create-key":
        print(json.dumps(generate_key(args.private)))
        return 0
    if args.command == "public-key":
        print(json.dumps({"public_key_id": export_public(args.private, args.destination)}))
        return 0
    if args.command == "verify-receipt":
        print(
            json.dumps(
                verify_against_lake(
                    Lake(args.lake),
                    read_message(args.receipt),
                    args.stream,
                    read_public(args.witness_public),
                ),
                sort_keys=True,
            )
        )
        return 0
    if (
        args.command in {"producer", "evidence-room"}
        and args.lake.resolve() == args.journal.resolve()
    ):
        parser.error("journal and lake must be separate files")
    if args.command in {"verify-journal", "evidence-room"} and not args.journal.is_file():
        parser.error("existing witness journal required")
    if args.command in {"producer", "witness"}:
        protected = [args.private, args.journal]
        if args.command == "producer":
            protected.append(args.lake)
        if any(p.resolve().is_relative_to(args.spool.resolve()) for p in protected):
            parser.error("keys, journal and evidence lake must be outside witness spool")
    journal = Journal(
        args.journal, args.stream, read_public(args.producer_public), read_public(args.witness_public)
    )
    state = journal.verify(args.retained_receipt if args.command == "verify-journal" else None)
    if args.command == "evidence-room":
        print(json.dumps(publish_witnessed_inventory(Lake(args.lake), journal, args.destination)))
        return 0
    if args.command == "verify-journal":
        print(
            json.dumps(
                {"anchor": state.anchor, "receipt_id": state.receipt_id, "execution_authority": False}
            )
        )
        return 0
    if args.iterations < 0 or not 0.1 <= args.interval <= 3600:
        parser.error("invalid service bounds")
    private = read_private(args.private)
    lake = None
    if args.command == "producer":
        lake = Lake(args.lake)
        lake.verify((state.sequence, state.head))
    count = 0
    while (args.iterations == 0 or count < args.iterations) and not args.stop_file.exists():
        result = (
            client_poll(lake, journal, args.spool, private, limit=args.limit)
            if lake is not None
            else witness_poll(journal, args.spool, private)
        )
        print(json.dumps(result, sort_keys=True), flush=True)
        count += 1
        if args.iterations == 0 or count < args.iterations:
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
