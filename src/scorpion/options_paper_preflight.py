"""Read-only, credential-redacted opening account and WebSocket readiness check."""
from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from .options_paper_history import zero_fill_history
from .options_paper_probe import OptionsPaperProbe, PaperProbeError
from .paper_artifact_io import publish_private_artifact
from .paper_storage_safety import paper_storage_runtime
from .paper_trade_updates import Connector, _paper_socket, _Socket, decode_stream_frame
from .provenance import canonical_json


async def authenticate_options_socket(probe: OptionsPaperProbe, socket: _Socket) -> None:
    """Validate exact authorization and subscription responses."""
    await socket.send_json({"action": "auth", "key": probe._key, "secret": probe._secret})
    reply = decode_stream_frame(await socket.receive(timeout=5))
    data = reply["data"]
    if (reply["stream"] != "authorization" or not isinstance(data, dict)
            or data.get("status") != "authorized" or data.get("action") != "authenticate"):
        raise PaperProbeError("stream authentication refused")
    await socket.send_json({"action": "listen", "data": {"streams": ["trade_updates"]}})
    reply = decode_stream_frame(await socket.receive(timeout=5))
    data = reply["data"]
    if (reply["stream"] != "listening" or not isinstance(data, dict)
            or data.get("streams") != ["trade_updates"]):
        raise PaperProbeError("stream subscription refused")


async def stream_subscription(
    probe: OptionsPaperProbe, connector: Connector = _paper_socket,
) -> None:
    """Authenticate, confirm subscription, then close. Never submit or consume orders."""
    async with asyncio.timeout(12), connector() as socket:
        await authenticate_options_socket(probe, socket)


async def opening_preflight(
    probe: OptionsPaperProbe, *, connector: Connector = _paper_socket,
) -> dict[str, object]:
    """Check a new exclusive campaign account; no account identity or balances emitted."""
    blockers: list[str] = []
    checks: dict[str, bool] = {}
    history_candidate: dict[str, object] | None = None
    storage = paper_storage_runtime()
    checks["storage_patch_known"] = storage.wal_reset_fix_known
    if not storage.wal_reset_fix_known:
        blockers.append("sqlite_wal_fix_unverified")
    try:
        probe.account()
        raw, _ = probe._get("/v2/account")
        if raw.get("trade_suspended_by_user") is not False:
            raise PaperProbeError("account suspension not verified")
    except Exception:
        checks["account_admitted"] = False
        blockers.append("account_admission_failed")
    else:
        checks["account_admitted"] = True
        for name, path in (
            ("history_empty", "/v2/orders?status=all&limit=500&nested=false"),
            ("working_orders_empty", "/v2/orders?status=open&limit=500&nested=false"),
            ("positions_empty", "/v2/positions"),
        ):
            try:
                value, _ = probe._read(path)
                checks[name] = isinstance(value, list) and len(value) == 0
                if name == "history_empty" and not checks[name]:
                    digest, count = zero_fill_history(value)
                    if count:
                        history_candidate = {"history_sha256": digest, "count": count}
            except Exception:
                checks[name] = False
            if not checks[name]:
                blockers.append(name + "_unverified")
        try:
            clock, _ = probe._get("/v2/clock")
            stamp = clock.get("timestamp")
            if not isinstance(stamp, str):
                raise PaperProbeError("broker clock missing")
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            checks["broker_clock_fresh"] = (
                type(clock.get("is_open")) is bool and parsed.utcoffset() is not None
                and abs((datetime.now(UTC) - parsed).total_seconds()) <= 5
            )
        except Exception:
            checks["broker_clock_fresh"] = False
        if not checks["broker_clock_fresh"]:
            blockers.append("broker_clock_unverified")
        try:
            await stream_subscription(probe, connector)
            checks["stream_subscription_acknowledged"] = True
        except Exception:
            checks["stream_subscription_acknowledged"] = False
            blockers.append("stream_subscription_unverified")
    return {
        "schema": "scorpion.options-paper-opening-preflight.v1",
        "authority": "READ_ONLY",
        "checked_at": datetime.now(UTC),
        "sqlite": storage.sqlite_version,
        "checks": checks,
        "zero_fill_history_candidate": (history_candidate
                                        if checks.get("working_orders_empty")
                                        and checks.get("positions_empty") else None),
        "blockers": blockers,
        "opening_checks_passed": not blockers,
        "authorizes_orders": False,
        "certifies_deployment": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-pin", required=True, help="Independently verified account ID")
    parser.add_argument("--out", type=Path, required=True, help="New private report path")
    args = parser.parse_args()
    try:
        report = asyncio.run(opening_preflight(OptionsPaperProbe(args.account_pin)))
        publish_private_artifact(args.out, canonical_json(report).encode())
    except Exception:
        print('{"status":"PREFLIGHT_FAILED","authorizes_orders":false}')
        return 1
    print(canonical_json(report))
    return int(bool(report["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
