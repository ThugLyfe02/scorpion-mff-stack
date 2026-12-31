"""Bounded supervised options stream monitor; hints never mutate ledger without REST proof."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
from pathlib import Path

from .fail_safe_control import NoTradeSafetyLatch
from .options_paper_execution import OPTIONS_EXECUTION_COMPONENT
from .options_paper_ledger import Observation, OptionPaperLedger
from .options_paper_operator import _existing_private
from .options_paper_preflight import authenticate_options_socket
from .options_paper_probe import OptionsPaperProbe, PaperProbeError, decode_order
from .paper_artifact_io import publish_private_artifact
from .paper_storage_safety import require_paper_storage_runtime
from .paper_trade_updates import Connector, _paper_socket, decode_stream_frame
from .provenance import canonical_json

_TERMINALS = frozenset({"FILLED", "CANCELLED", "REJECTED", "EXPIRED"})
_EVENTS = {"new": "WORKING", "accepted": "WORKING", "pending_new": "WORKING",
           "partial_fill": "PARTIAL", "fill": "FILLED", "canceled": "CANCELLED",
           "rejected": "REJECTED", "expired": "EXPIRED"}


def _consistent(hint: Observation, observed: Observation) -> bool:
    return (
        (hint.account, hint.client_id, hint.broker_id, hint.symbol, hint.side,
         hint.quantity, hint.limit_cents) ==
        (observed.account, observed.client_id, observed.broker_id, observed.symbol,
         observed.side, observed.quantity, observed.limit_cents)
        and observed.filled >= hint.filled
        and (hint.state not in _TERMINALS
             or (observed.state, observed.filled) == (hint.state, hint.filled))
    )


class OptionsPaperMonitor:
    """Never arms the latch; disconnect, unsafe hint or monitor exit trips it."""

    def __init__(self, ledger: OptionPaperLedger, probe: OptionsPaperProbe,
                 latch: NoTradeSafetyLatch, *, connector: Connector = _paper_socket) -> None:
        if ledger.account != probe._account:
            raise PaperProbeError("monitor account mismatch")
        self.ledger, self.probe, self.latch = ledger, probe, latch
        self.connector = connector

    def process(self, frame: str | bytes) -> bool:
        envelope = decode_stream_frame(frame)
        data = envelope["data"]
        if envelope["stream"] != "trade_updates" or not isinstance(data, dict):
            raise PaperProbeError("stream scope refused")
        event, order = data.get("event"), data.get("order")
        if (not isinstance(event, str) or event not in _EVENTS or not isinstance(order, dict)
                or not isinstance(order.get("client_order_id"), str)):
            raise PaperProbeError("unsupported or incomplete option update")
        identity = order["client_order_id"]
        raw = frame.encode() if isinstance(frame, str) else frame
        hint = decode_order(self.ledger.account, identity, order, hashlib.sha256(raw).hexdigest())
        if hint.state != _EVENTS[event]:
            raise PaperProbeError("event status mismatch")
        rows, _ = self.ledger.execution_view()
        if not any(r["intent_id"] == identity and r["state"] != "PREPARED" for r in rows):
            raise PaperProbeError("foreign or unreviewed stream order")
        observed = self.probe.order(identity)
        if not _consistent(hint, observed):
            raise PaperProbeError("REST evidence lags or contradicts stream hint")
        return self.ledger.observe(observed)

    async def run(self, duration_seconds: int) -> dict[str, object]:
        if type(duration_seconds) is not int or not 1 <= duration_seconds <= 3600:
            raise ValueError("supervised monitor duration bound")
        processed = 0
        reason = "supervised_monitor_ended"
        subscribed = False
        try:
            await asyncio.to_thread(self.probe.account)
            async with self.connector() as socket:
                async with asyncio.timeout(12):
                    await authenticate_options_socket(self.probe, socket)
                subscribed = True
                deadline = asyncio.get_running_loop().time() + duration_seconds
                while asyncio.get_running_loop().time() < deadline:
                    remaining = deadline - asyncio.get_running_loop().time()
                    try:
                        frame = await socket.receive(timeout=remaining)
                    except TimeoutError:
                        if asyncio.get_running_loop().time() < deadline - 0.1:
                            raise PaperProbeError("premature stream timeout") from None
                        break
                    await asyncio.to_thread(self.process, frame)
                    processed += 1
        except Exception:
            reason = "options_monitor_fault"
        finally:
            self.latch.trip_no_trade(OPTIONS_EXECUTION_COMPONENT, reason=reason,
                                     actor="options-paper-monitor")
        return {"schema": "scorpion.options-monitor.v1", "authority": "RECONCILIATION_ONLY",
                "subscribed": subscribed, "processed_hints": processed, "status": reason,
                "authorizes_orders": False, "latch_tripped": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--latch", type=Path, required=True)
    parser.add_argument("--account-pin", required=True)
    parser.add_argument("--portfolio-cap-cents", type=int, required=True)
    parser.add_argument("--duration-seconds", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        require_paper_storage_runtime()
        _existing_private(args.ledger)
        _existing_private(args.latch)
        if args.ledger.resolve() == args.latch.resolve():
            raise ValueError("separate latch path required")
        monitor = OptionsPaperMonitor(
            OptionPaperLedger(args.ledger, args.account_pin, args.portfolio_cap_cents),
            OptionsPaperProbe(args.account_pin), NoTradeSafetyLatch(args.latch),
        )
        report = asyncio.run(monitor.run(args.duration_seconds))
        publish_private_artifact(args.out, canonical_json(report).encode())
        print(canonical_json(report))
        return int(report["status"] != "supervised_monitor_ended")
    except Exception:
        print('{"status":"MONITOR_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
