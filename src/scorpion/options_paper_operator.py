"""Explicit operator CLI. No automatic invocation, signing, or worker activation."""
from __future__ import annotations

import argparse
import json
import os
import stat
from datetime import datetime
from pathlib import Path

from .fail_safe_control import NoTradeSafetyLatch
from .options_paper_execution import (
    OPTIONS_EXECUTION_COMPONENT,
    DispatchPermit,
    OptionsPaperExecution,
)
from .options_paper_history import HistoryApproval
from .options_paper_ledger import OptionPaperLedger
from .options_paper_probe import ORIGIN, _pairs, _reject_constant
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash


def _existing_private(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("existing private regular file required")


def _private_json(path: Path) -> object:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("existing private regular file required")
        raw = handle.read(16_385)
    if len(raw) > 16_384:
        raise ValueError("permit exceeds byte bound")
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_reject_constant)


def load_permit(path: Path) -> DispatchPermit:
    data = _private_json(path)
    fields = {
        "schema", "authority", "origin", "account", "client_id", "operation",
        "book_sha256", "safety_sha256", "issued_at", "expires_at", "signature",
    }
    if (not isinstance(data, dict) or data.keys() != fields
            or any(not isinstance(v, str) for v in data.values())
            or data["schema"] != "scorpion.options-paper-dispatch.v1"
            or data["authority"] != "PAPER_ONLY" or data["origin"] != ORIGIN):
        raise ValueError("invalid permit schema")
    return DispatchPermit(
        data["account"], data["client_id"], data["operation"], data["book_sha256"],
        data["safety_sha256"],
        datetime.fromisoformat(data["issued_at"]), datetime.fromisoformat(data["expires_at"]),
        bytes.fromhex(data["signature"]),
    )


def load_history_approval(path: Path) -> HistoryApproval:
    data = _private_json(path)
    fields = {"schema", "authority", "account", "history_sha256", "count",
              "reviewed_at", "signature"}
    if (not isinstance(data, dict) or data.keys() != fields
            or type(data["count"]) is not int
            or any(not isinstance(data[k], str) for k in fields - {"count"})
            or data["schema"] != "scorpion.options-opening-history.v1"
            or data["authority"] != "PAPER_OPENING_ZERO_FILL_ONLY"):
        raise ValueError("invalid opening history approval schema")
    return HistoryApproval(
        data["account"], data["history_sha256"], data["count"],
        datetime.fromisoformat(data["reviewed_at"]), bytes.fromhex(data["signature"]),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=("review-view", "admit-history", "dispatch", "reconcile",
                              "expire-unclaimed-screenshots", "screenshot-observatory"),
    )
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--account-pin", required=True)
    parser.add_argument("--portfolio-cap-cents", required=True, type=int)
    parser.add_argument("--latch", type=Path)
    parser.add_argument("--reviewer-public-key")
    parser.add_argument("--permit", type=Path)
    parser.add_argument("--client-id")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--screenshot-journal", type=Path)
    parser.add_argument("--screenshot-quote", type=Path)
    args = parser.parse_args()
    try:
        _existing_private(args.ledger)
        ledger = OptionPaperLedger(args.ledger, args.account_pin, args.portfolio_cap_cents)
        if args.latch is None:
            raise ValueError("independently provisioned latch required")
        _existing_private(args.latch)
        if args.latch.resolve() == args.ledger.resolve():
            raise ValueError("separate latch file required")
        latch = NoTradeSafetyLatch(args.latch)
        if args.operation == "expire-unclaimed-screenshots":
            if args.screenshot_journal is not None or args.screenshot_quote is not None:
                raise ValueError("expiry operation does not accept quote inputs")
            count = ledger.expire_unclaimed_screenshots()
            print(canonical_json({"status": "UNCLAIMED_EXPIRY_PROCESSED", "count": count,
                                  "authorizes_orders": False}))
            return 0
        if args.operation == "screenshot-observatory":
            if args.out is None:
                raise ValueError("private observatory output required")
            from .screenshot_execution_observatory import report

            publish_private_artifact(args.out, canonical_json(report(ledger)).encode())
            return 0
        if args.operation == "review-view":
            if args.out is None:
                raise ValueError("private review output required")
            rows, digest = ledger.execution_view()
            safety = latch.state(OPTIONS_EXECUTION_COMPONENT)
            publish_private_artifact(args.out, canonical_json({
                "schema": "scorpion.options-paper-review-view.v1",
                "account": ledger.account, "book_sha256": digest, "orders": rows,
                "safety_sha256": stable_hash(safety), "safety_state": safety,
                "opening_history_pin": ledger.history_pin(),
                "authorizes_orders": False,
            }).encode())
            print('{"status":"REVIEW_VIEW_WRITTEN","authorizes_orders":false}')
            return 0
        if args.reviewer_public_key is None:
            raise ValueError("independently provisioned reviewer key required")
        gate = None
        if args.screenshot_journal is not None or args.screenshot_quote is not None:
            if (args.operation != "dispatch" or args.screenshot_journal is None
                    or args.screenshot_quote is None):
                raise ValueError("paired screenshot gate inputs required for dispatch")
            from .screenshot_dispatch_gate import ScreenshotDispatchGate

            _existing_private(args.screenshot_journal)
            quote_path = args.screenshot_quote

            def read_quote() -> dict[str, object]:
                data = _private_json(quote_path)
                if not isinstance(data, dict):
                    raise ValueError("signed screenshot quote required")
                return data

            gate = ScreenshotDispatchGate(args.screenshot_journal, read_quote)
        execution = OptionsPaperExecution(
            ledger, bytes.fromhex(args.reviewer_public_key), latch=latch, screenshot_gate=gate,
        )
        if args.operation == "admit-history":
            if args.permit is None:
                raise ValueError("signed history approval required")
            execution.admit_opening_history(load_history_approval(args.permit))
            print('{"status":"OPENING_HISTORY_PINNED","authorizes_orders":false}')
        elif args.operation == "dispatch":
            if args.permit is None:
                raise ValueError("signed permit required")
            execution.dispatch(load_permit(args.permit))
            print('{"status":"MUTATION_SENT_RECONCILIATION_REQUIRED","authorizes_orders":false}')
        else:
            if args.client_id is None:
                raise ValueError("exact client ID required")
            execution.reconcile(args.client_id)
            print('{"status":"OBSERVATION_PROCESSED","authorizes_orders":false}')
    except Exception:
        print('{"status":"REFUSED_OR_UNCERTAIN","authorizes_orders":false}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

