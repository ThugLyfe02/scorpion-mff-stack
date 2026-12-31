"""Offline commands for integration verification and reproducible lab runs."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from .evidence import Ledger, Observation
from .quant import analyze
from .sources import verify_sources, tutor_skill


def demo(path, *, gs=False, arctic=False):
    ledger = Ledger(path)
    ledger.initialize()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    prices = [100, 103, 99, 101, 107, 106]
    rows = [Observation("SYNTH_DEMO", (start + timedelta(days=i)).isoformat(),
                        (start + timedelta(days=i, seconds=1)).isoformat(), price)
            for i, price in enumerate(prices)]
    ledger.admit_synthetic(rows)
    key = ledger.seal("SYNTH_DEMO", (start + timedelta(days=len(prices))).isoformat())
    result = {"quant": analyze(ledger, key, gs=gs)}
    if arctic:
        from .arctic_lab import qualify
        result["arctic"] = qualify(ledger, key, allow_nonproduction=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("verify-sources")
    sub.add_parser("tutor-skill")
    lab = sub.add_parser("demo")
    lab.add_argument("--ledger", required=True)
    lab.add_argument("--gs", action="store_true")
    lab.add_argument("--arctic-nonproduction", action="store_true")
    args = parser.parse_args()
    if args.command == "tutor-skill":
        print(tutor_skill())
    elif args.command == "verify-sources":
        print(json.dumps(verify_sources(), indent=2))
    else:
        print(json.dumps(demo(args.ledger, gs=args.gs, arctic=args.arctic_nonproduction), indent=2))


if __name__ == "__main__":
    main()
