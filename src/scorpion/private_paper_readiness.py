"""Non-authorizing, bounded host-side provider readiness evidence.

Designed for a dedicated systemd identity with systemd credentials.
No execution ledger or dispatch/safety-latch interface is opened here.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import stat
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .options_paper_preflight import opening_preflight
from .options_paper_probe import OptionsPaperProbe
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json

_REQUIRED = frozenset({"OPRA.PILLAR", "GLBX.MDP3"})
_TOOLS = frozenset({"capabilities", "catalog", "dataset", "estimate"})
_CREDENTIALS = frozenset({"alpaca-key", "alpaca-secret", "alpaca-account-pin", "databento-key"})
_MAX_REPORTS = 180
_MAX_CREDENTIAL = 512
Probe = Callable[[], Awaitable[dict[str, object]]]


def credential(directory: Path, name: str) -> str:
    """Read one fixed credential without accepting symlinks, broad modes or control bytes."""
    if name not in _CREDENTIALS:
        raise ValueError("unknown credential")
    fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                or info.st_uid not in (0, os.geteuid())):
            raise ValueError("credential protection refused")
        raw = source.read(_MAX_CREDENTIAL + 1)
    if len(raw) > _MAX_CREDENTIAL:
        raise ValueError("credential length refused")
    value = raw.decode("ascii").removesuffix("\n")
    if not re.fullmatch(r"[!-~]{1,256}", value):
        raise ValueError("credential format refused")
    return value


def reserve_report(directory: Path) -> Path:
    """Require a private directory and stop when evidence retention is full; never delete."""
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077
            or info.st_uid != os.geteuid()):
        raise ValueError("private evidence directory required")
    with os.scandir(directory) as entries:
        for count, _ in enumerate(entries, start=1):
            if count >= _MAX_REPORTS:
                raise ValueError("evidence retention full")
    return directory / f"readiness-{uuid4().hex}.json"


async def native_broker(directory: Path) -> dict[str, object]:
    pin = credential(directory, "alpaca-account-pin")
    key = credential(directory, "alpaca-key")
    secret = credential(directory, "alpaca-secret")
    names = ("SCORPION_OPTIONS_ALPACA_PAPER_KEY", "SCORPION_OPTIONS_ALPACA_PAPER_SECRET")
    previous = {name: os.environ.get(name) for name in names}
    try:
        os.environ[names[0]], os.environ[names[1]] = key, secret
        probe = OptionsPaperProbe(pin)
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    return await opening_preflight(probe)


async def native_metadata(directory: Path) -> dict[str, object]:
    """Exercise the actual subprocess and MCP protocol, not a parallel HTTP implementation."""
    params = StdioServerParameters(
        command=sys.executable, args=["-I", "-m", "scorpion.private_databento_mcp"],
        env={"DATABENTO_API_KEY": credential(directory, "databento-key")},
    )
    async with (
        asyncio.timeout(25),
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        tools = (await session.list_tools()).tools
        if (len(tools) != len(_TOOLS) or {tool.name for tool in tools} != _TOOLS
                or any(tool.annotations is None or tool.annotations.readOnlyHint is not True
                       or tool.annotations.destructiveHint is not False for tool in tools)):
            raise ValueError("MCP authority mismatch")
        result = await session.call_tool("catalog", {})
        if result.isError or not isinstance(result.structuredContent, dict):
            raise ValueError("MCP catalog refused")
        return result.structuredContent


async def readiness(broker: Probe, metadata: Probe) -> dict[str, object]:
    """Project provider data to known booleans; do not leak upstream error text or IDs."""
    checks = dict.fromkeys((
        "broker_account", "broker_clock", "broker_stream", "flat_positions",
        "no_working_orders", "empty_history", "sqlite_wal_fix",
        "databento_catalog", "required_datasets_visible",
    ), False)
    history_review_candidate = False
    try:
        report = await broker()
        values = report.get("checks")
        if isinstance(values, dict) and report.get("authority") == "READ_ONLY":
            for check, source in (
                ("broker_account", "account_admitted"),
                ("broker_clock", "broker_clock_fresh"),
                ("broker_stream", "stream_subscription_acknowledged"),
                ("flat_positions", "positions_empty"),
                ("no_working_orders", "working_orders_empty"),
                ("empty_history", "history_empty"),
                ("sqlite_wal_fix", "storage_patch_known"),
            ):
                checks[check] = values.get(source) is True
            history_review_candidate = (
                checks["broker_account"] and checks["flat_positions"]
                and checks["no_working_orders"] and not checks["empty_history"]
                and isinstance(report.get("zero_fill_history_candidate"), dict)
            )
    except Exception:
        pass
    try:
        observation = await metadata()
        checks["databento_catalog"] = (
            observation.get("authority") == "METADATA_ONLY"
            and observation.get("status") == "CATALOG_RETURNED"
            and observation.get("authorizes_download") is False
            and observation.get("verifies_live_entitlement") is False
            and type(observation.get("purchase_limit_usd")) is int
            and observation.get("purchase_limit_usd") == 0
        )
        visible = observation.get("datasets")
        checks["required_datasets_visible"] = (
            checks["databento_catalog"] and isinstance(visible, list)
            and all(isinstance(x, str) for x in visible) and set(visible) >= _REQUIRED
        )
    except Exception:
        pass
    return {
        "schema": "scorpion.private-paper-host-readiness.v1",
        "authority": "READ_ONLY", "checked_at": datetime.now(UTC),
        "checks": checks,
        "blockers": sorted(name for name, passed in checks.items() if not passed),
        "opening_readiness_checks_passed": all(checks.values()),
        "history_review_candidate": history_review_candidate,
        "authorizes_orders": False, "authorizes_download": False,
        "certifies_live_entitlement": False, "certifies_independent_identity": False,
        "certifies_execution": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        credential_directory = Path(os.environ["CREDENTIALS_DIRECTORY"])
        if not credential_directory.is_absolute():
            raise ValueError("absolute credentials directory required")
        out = reserve_report(args.state_dir)
        report = asyncio.run(readiness(
            lambda: native_broker(credential_directory),
            lambda: native_metadata(credential_directory),
        ))
        digest = publish_private_artifact(out, canonical_json(report).encode())
        print(canonical_json({"status": "READINESS_RECORDED", "sha256": digest,
                              "blockers": report["blockers"], "authorizes_orders": False}))
        return int(bool(report["blockers"]))
    except Exception:
        print('{"status":"READINESS_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
