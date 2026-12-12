"""``scorpion`` operator commands for the paper execution core.

scorpion run-session            one supervised asyncio paper session (systemd ExecStart)
scorpion preflight              gate run by ExecStartPre; non-zero keeps the unit down
scorpion replay --date D        deterministic fwd-v2.1 replay of a calls+bars fixture
scorpion latch status|clear     inspect / clear (person only) the NO_TRADE latch
scorpion pull --estimate ...    Databento cost estimate; a pull needs cost <= $30 or approval
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from .broker import ExecutionMode
from .config import (
    DATABENTO_COST_CAP_USD,
    EXECUTION_COMPONENT,
    FORWARD_RULES_SHA256,
    MARKET_TZ,
    ForwardRules,
    load_forward_rules,
)
from .execution_model import DayBars, MinuteBar
from .fail_safe_control import NoTradeSafetyLatch, SafetyMode
from .fill_logger import build_rows, write_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
REPLAY_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "replay_fixture.json"
REPLAY_GOLDEN = REPO_ROOT / "tests" / "fixtures" / "replay_golden.csv"
LOGGER = logging.getLogger("scorpion.exec")


def state_dir() -> Path:
    return Path(os.environ.get("SCORPION_STATE_DIR", REPO_ROOT / "var"))


def latch_path() -> Path:
    return state_dir() / "safety_latch.db"


def open_latch() -> NoTradeSafetyLatch:
    path = latch_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return NoTradeSafetyLatch(path)


# ------------------------------------------------------------------------------------- replay


def load_fixture(
    path: str | Path, rules: ForwardRules
) -> tuple[list[dict[str, object]], dict[str, dict[str, DayBars]]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    calls = list(payload["calls"])
    store: dict[str, dict[str, DayBars]] = {}
    for symbol, raw_bars in payload["bars"].items():
        days: dict[str, list[MinuteBar]] = {}
        for ts, o, h, low, c in raw_bars:
            stamp = datetime.fromisoformat(ts)
            days.setdefault(stamp.astimezone(MARKET_TZ).strftime("%Y-%m-%d"), []).append(
                MinuteBar(stamp, float(o), float(h), float(low), float(c))
            )
        store[symbol] = {
            day: DayBars(
                bars, session_open=rules.session_open_et, session_last=rules.session_last_bar_et
            )
            for day, bars in days.items()
        }
    return calls, store


def replay_csv(
    fixture: str | Path, *, only_date: str | None = None, rules: ForwardRules | None = None
) -> str:
    rules = rules or load_forward_rules()
    calls, store = load_fixture(fixture, rules)
    return write_csv(build_rows(calls, store, rules, only_date=only_date))


# ---------------------------------------------------------------------------------- preflight


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def _databento_auth_check(timeout_s: float = 10.0) -> CheckResult:
    from .databento_feed import historical_client, redact

    async def probe() -> object:
        client = historical_client()
        return await asyncio.wait_for(asyncio.to_thread(client.metadata.list_datasets), timeout_s)

    try:
        datasets = asyncio.run(probe())
    except Exception as exc:
        return CheckResult("databento_auth", False, redact(f"{type(exc).__name__}: {exc}")[:200])
    count = len(datasets) if isinstance(datasets, list) else 0
    return CheckResult("databento_auth", count > 0, f"{count} datasets visible")


def preflight_checks(
    *,
    today: date | None = None,
    feed_check: Callable[[], CheckResult] = _databento_auth_check,
    min_free_bytes: int = 1 << 30,
    environ: Mapping[str, str] = os.environ,
) -> tuple[list[CheckResult], bool]:
    """Returns (results, market_open). Any failed result means: do not start, page."""

    from .session_calendar import CalendarNotCovered, session_hours

    results: list[CheckResult] = []
    day = today or datetime.now(MARKET_TZ).date()
    try:
        hours = session_hours(day)
    except CalendarNotCovered as exc:
        return [CheckResult("xnys_calendar", False, str(exc))], False
    if hours is None:
        return [CheckResult("xnys_session", True, f"{day} is not an XNYS session")], False
    results.append(CheckResult("xnys_session", True, f"{hours[0].time()}-{hours[1].time()} ET"))

    state = open_latch().state(EXECUTION_COMPONENT)
    results.append(
        CheckResult("latch", state.mode is SafetyMode.NORMAL, f"{state.mode.value}: {state.reason}")
    )

    mode = environ.get("SCORPION_BROKER_MODE", "PAPER")
    results.append(CheckResult("broker_mode", mode in {m.value for m in ExecutionMode}, mode))

    target = state_dir()
    target.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(target).free
    results.append(CheckResult("disk_free", free >= min_free_bytes, f"{free / 2**30:.1f} GiB free"))

    try:
        rules = load_forward_rules()
        results.append(CheckResult("rules_lock", rules.sha256 == FORWARD_RULES_SHA256, rules.sha256))
    except Exception as exc:
        results.append(CheckResult("rules_lock", False, f"{type(exc).__name__}: {exc}"))
        rules = None
    if rules is not None and REPLAY_FIXTURE.exists() and REPLAY_GOLDEN.exists():
        produced = replay_csv(REPLAY_FIXTURE, rules=rules).encode("utf-8")
        results.append(
            CheckResult(
                "golden_replay", produced == REPLAY_GOLDEN.read_bytes(), f"{len(produced)} bytes"
            )
        )
    else:
        results.append(CheckResult("golden_replay", False, "fixture or golden missing"))
    results.append(feed_check())
    return results, True


async def _probe_live_quote(client: object, symbol: str, timeout_s: float) -> dict[str, object]:
    """Bounded operator-initiated live entitlement check; no order path."""
    from .databento_feed import DatabentoLiveClient

    if not isinstance(client, DatabentoLiveClient):
        raise ValueError("expected Databento live adapter")
    if not symbol.isascii() or not 1 <= len(symbol) <= 12 or not symbol.replace(".", "").isalnum():
        raise ValueError("invalid probe symbol")
    if not 0 < timeout_s <= 60:
        raise ValueError("invalid live probe timeout")
    async with asyncio.timeout(timeout_s):
        async with aclosing(client.stream([symbol], snapshot=False)) as stream:
            async for row in stream:
                if row.symbol != symbol:
                    continue
                observed_ns = time.time_ns()
                age_ns = observed_ns - row.ts_event_ns
                if (
                    row.bid is None or row.ask is None
                    or not row.bid.is_finite() or not row.ask.is_finite()
                    or not 0 < row.bid <= row.ask
                    or not 0 <= age_ns <= 3_000_000_000
                    or row.bid_size is None or row.ask_size is None
                    or row.bid_size <= 0 or row.ask_size <= 0
                    or not row.publisher_id or not row.instrument_id
                ):
                    continue
                return {
                    "ok": True, "authority": "RESEARCH_ONLY",
                    "dataset": client.dataset, "schema": client.schema, "symbol": symbol,
                    "event_age_ms": age_ns / 1_000_000, "publisher_id": row.publisher_id,
                    "observed_ns": observed_ns, "event_ns": row.ts_event_ns,
                    "instrument_id": row.instrument_id,
                    "usable_displayed_depth": True, "certifies_continuity": False,
                    "authorizes_orders": False,
                }
    raise RuntimeError("live stream ended without usable quote")


# --------------------------------------------------------------------------------- run-session


async def _run_session(args: argparse.Namespace) -> int:
    from .alerts import Pager
    from .databento_feed import DatabentoFeed, DatabentoLiveClient, SecretRedactingFilter
    from .domain import RawDiscordMessage
    from .fastpath import QuoteCache
    from .health import FeedHealthMonitor
    from .ingest.discord import DiscordSignalClient
    from .paper_worker import SupervisedPaperWorker, load_worker_authorization
    from .session_calendar import session_hours
    from .session_service import (
        Journal,
        JournalError,
        LatchMirror,
        PaperExecutionSession,
        stop_time_utc,
        supervise,
    )

    for handler in logging.getLogger().handlers:
        handler.addFilter(SecretRedactingFilter())
    rules = load_forward_rules()
    if rules.sha256 != FORWARD_RULES_SHA256:
        LOGGER.error("rules lock hash mismatch; refusing to run")
        return 2
    today = datetime.now(MARKET_TZ).date()
    hours = session_hours(today)
    if hours is None:
        LOGGER.info("%s is not an XNYS session; exiting cleanly", today)
        return 0
    cache = QuoteCache()
    latch = LatchMirror(open_latch())
    pager = Pager()
    authors = frozenset(
        a.strip() for a in os.environ.get("SCORPION_SIGNAL_AUTHOR_IDS", "").split(",") if a.strip()
    )
    token = os.environ.get("SCORPION_DISCORD_TOKEN", "").strip()
    if not args.no_discord and (not token or not authors):
        LOGGER.error("paper session requires Discord token and explicit author allowlist")
        return 2
    try:
        mode = ExecutionMode(os.environ.get("SCORPION_BROKER_MODE", "PAPER"))
    except ValueError:
        LOGGER.error("unsupported execution mode; paper session refused")
        return 2
    if getattr(args, "capture_market", False) and mode is not ExecutionMode.PAPER:
        LOGGER.error("market capture requires PAPER mode")
        return 2
    worker_values = (
        args.paper_worker_config, args.paper_worker_sha256, args.paper_risk_policy,
        args.paper_ledger,
    )
    worker_enabled = args.authorize_paper_worker
    if (
        (worker_enabled and (not all(worker_values) or not latch.armed or args.no_discord
                             or not args.capture_market or mode is not ExecutionMode.PAPER))
        or (not worker_enabled and (any(worker_values) or args.paper_stream_hints))
    ):
        LOGGER.error("worker requires explicit authorization, pins, ingress, capture and PAPER")
        return 2
    if worker_enabled:
        from .paper_storage_safety import sqlite_wal_patch_supported

        if not sqlite_wal_patch_supported():
            LOGGER.error("paper worker requires a SQLite release with upstream WAL-reset fix")
            return 2
    if worker_enabled and datetime.now(MARKET_TZ) >= hours[0]:
        LOGGER.error("qualified worker requires a pre-open start")
        return 2
    try:
        journal = Journal(
            state_dir() / "journal" / f"{today.isoformat()}.jsonl", require_lossless=True,
            retain_durable_view=worker_enabled,
        )
    except (OSError, JournalError) as exc:
        latch.trip(f"journal_start:{type(exc).__name__}")
        LOGGER.error("paper journal unavailable; no session started")
        return 2
    worker = None
    if worker_enabled:
        try:
            authorization = load_worker_authorization(
                args.paper_worker_config, args.paper_worker_sha256,
            )
            worker = SupervisedPaperWorker(
                authorization=authorization, risk_path=args.paper_risk_policy,
                ledger_path=args.paper_ledger, source=journal,
                audit_path=state_dir() / "paper-worker" / f"{today.isoformat()}.jsonl",
                latch_path=latch_path(), trip=latch.trip, stream_hints=args.paper_stream_hints,
            )
        except Exception as exc:
            latch.trip(f"worker_start:{type(exc).__name__}")
            journal.close()
            LOGGER.error("worker initialization refused")
            return 2
    capture_market = bool(getattr(args, "capture_market", False))
    session = PaperExecutionSession(
        rules=rules,
        cache=cache,
        latch=latch,
        pager=pager,
        journal=journal,
        allowed_author_ids=authors or None,
        strict_runtime=True, capture_market=capture_market, mode=mode,
        on_intent=worker.offer if worker is not None else None,
    )
    monitor = FeedHealthMonitor(cache, session.stale, started_mono_ns=time.monotonic_ns())
    feed_client = DatabentoLiveClient()
    feed = DatabentoFeed(
        feed_client, cache, ("QQQ", "SPY"), on_skew=monitor.observe_skew,
        on_observation=session.on_market_observation if capture_market else None,
    )
    queue: asyncio.Queue[tuple[RawDiscordMessage, int]] = asyncio.Queue(maxsize=512)
    overflow = asyncio.Event()
    open_et, close_et = hours

    def session_open() -> bool:
        now = datetime.now(MARKET_TZ)
        return now.replace(hour=9, minute=10, second=0, microsecond=0) <= now < close_et

    async def sink(raw: RawDiscordMessage) -> None:
        try:
            queue.put_nowait((raw, time.perf_counter_ns()))
        except asyncio.QueueFull:
            # Discord callbacks can swallow raised exceptions. Signal the supervised
            # task explicitly and immediately close the paper admission latch.
            overflow.set()
            latch.trip("ingress_queue_overflow")

    ingest_run: Callable[[], object] | None = None
    client: DiscordSignalClient | None = None
    if not args.no_discord:
        discord_client = DiscordSignalClient(sink)
        client = discord_client

        async def discord_ingress() -> None:
            async def start_client() -> None:
                await discord_client.start(token)
                raise RuntimeError("discord_client_ended")

            async def watch_overflow() -> None:
                await overflow.wait()
                raise RuntimeError("ingress_queue_overflow")

            async with asyncio.TaskGroup() as group:
                group.create_task(start_client())
                group.create_task(watch_overflow())

        ingest_run = discord_ingress
    try:
        start_safety = await asyncio.to_thread(latch.latch.verify_integrity, latch.component)
        journal.submit({
            "kind": "session_start", "session_date": today.isoformat(),
            "ts_utc": datetime.now(UTC).isoformat(), "mode": mode.value,
            "rules_sha256": rules.sha256, "signal_ingress_enabled": not args.no_discord,
            "latch_armed": latch.armed, "safety_integrity_valid": start_safety.valid,
            "safety_event_count": start_safety.events,
            "market_capture_enabled": capture_market, "market_dataset": feed_client.dataset,
            "market_schema": feed_client.schema,
        })
        await supervise(
            session,
            monitor=monitor,
            feed_run=feed.run,
            ingest_queue=queue,
            session_open=session_open,
            stop_at_utc=stop_time_utc(close_et),
            on_new_symbol=feed.add_symbol,
            ingest_run=ingest_run,
            worker_run=worker.run if worker is not None else None,
            worker_heartbeat=worker.heartbeat if worker is not None else None,
            worker_stop=worker.stop_admission if worker is not None else None,
        )
        end_safety = await asyncio.to_thread(latch.latch.verify_integrity, latch.component)
        journal.submit({
            "kind": "session_end", "session_date": today.isoformat(),
            "ts_utc": datetime.now(UTC).isoformat(), "mode": mode.value,
            "rules_sha256": rules.sha256, "feed_disconnects": feed.stats.disconnects,
            "feed_messages": feed.stats.messages, "ingress_overflow": overflow.is_set(),
            "pending_ingress": queue.qsize(), "latch_armed": latch.armed,
            "safety_integrity_valid": end_safety.valid, "safety_event_count": end_safety.events,
            "feed_first_usable_recv_wall_ns": feed.stats.first_usable_recv_wall_ns,
            "ingress_scope_ready_ts_utc": (
                client.first_forward_scope_ready_ts_utc.isoformat()
                if client is not None and client.first_forward_scope_ready_ts_utc else None
            ),
            "ingress_first_disconnect_ts_utc": (
                client.first_disconnect_ts_utc.isoformat()
                if client is not None and client.first_disconnect_ts_utc else None
            ),
            "ingress_callback_failures": client.callback_failures if client is not None else None,
            "market_records": session.market_records,
        })
    finally:
        try:
            journal.close()
        except JournalError:
            latch.trip("journal_close_failed")
            raise
        (state_dir() / "latency").mkdir(parents=True, exist_ok=True)
        (state_dir() / "latency" / f"{today.isoformat()}.json").write_text(
            json.dumps(session.latency.summary_ms(), indent=2)
        )
    return 0


# -------------------------------------------------------------------------------------- main


def _print(payload: object) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scorpion")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run-session")
    run.add_argument("--no-discord", action="store_true", help="feed/health only (drills)")
    run.add_argument("--capture-market", action="store_true", help="bounded paper quote capture")
    run.add_argument("--authorize-paper-worker", action="store_true")
    run.add_argument("--paper-worker-config", type=Path)
    run.add_argument("--paper-stream-hints", "--paper-trade-updates",
                     dest="paper_stream_hints", action="store_true")
    run.add_argument("--paper-worker-sha256")
    run.add_argument("--paper-risk-policy", type=Path)
    run.add_argument("--paper-ledger", type=Path)
    probe = sub.add_parser("paper-feed-probe")
    probe.add_argument("--symbol", default="SPY")
    probe.add_argument("--timeout", type=float, default=20.0)
    probe.add_argument("--authorize-subscription", action="store_true", required=True)
    sub.add_parser("preflight")
    sub.add_parser("paper-storage-check")
    journal_verify = sub.add_parser("verify-paper-journal")
    journal_verify.add_argument("--journal", type=Path, required=True)
    market_replay = sub.add_parser("paper-market-replay")
    market_source = market_replay.add_mutually_exclusive_group(required=True)
    market_source.add_argument("--journal", type=Path)
    market_source.add_argument("--recovered", type=Path)
    market_stress = sub.add_parser("paper-market-stress")
    market_stress.add_argument("--journal", type=Path, required=True)
    campaign = sub.add_parser("paper-campaign-check")
    campaign.add_argument("--worker-config", type=Path, required=True)
    campaign.add_argument("--worker-sha256", required=True)
    campaign.add_argument("--risk-policy", type=Path, required=True)
    campaign.add_argument("--ledger", type=Path, required=True)
    campaign.add_argument("--samples", type=int, default=3)
    campaign.add_argument("--pre-open", action="store_true")
    campaign.add_argument("--authorize-paper-api", action="store_true", required=True)
    collect = sub.add_parser("paper-collect-venue")
    collect.add_argument("--policy", type=Path, required=True)
    collect.add_argument("--policy-sha256", required=True)
    collect.add_argument("--out", type=Path, required=True)
    collect.add_argument("--pre-open", action="store_true")
    collect.add_argument("--authorize-paper-api", action="store_true", required=True)
    ops_report = sub.add_parser("paper-campaign-report")
    for name in ("journal", "audit", "worker-config", "risk-policy", "ledger"):
        ops_report.add_argument("--" + name, type=Path, required=True)
    for name in ("worker-sha256", "ledger-head"):
        ops_report.add_argument("--" + name, required=True)
    draft = sub.add_parser("paper-prepare-outcomes")
    for name in ("journal", "audit", "worker-config", "risk-policy", "ledger",
                 "trust", "source-artifact", "out"):
        draft.add_argument("--" + name, type=Path, required=True)
    for name in ("worker-sha256", "ledger-head", "trust-sha256", "source-sha256"):
        draft.add_argument("--" + name, required=True)
    capture_bench = sub.add_parser("paper-capture-benchmark")
    capture_bench.add_argument("--samples", type=int, default=2048)
    capture_bench.add_argument("--batch", type=int, default=64)
    capture_bench.add_argument("--rate", type=int, default=0)
    capture_bench.add_argument("--workspace", type=Path)
    paper_init = sub.add_parser("paper-order-init")
    paper_status = sub.add_parser("paper-order-status")
    paper_submit = sub.add_parser("paper-order-submit")
    paper_recover = sub.add_parser("paper-order-recover")
    paper_cancel = sub.add_parser("paper-order-cancel")
    paper_sweep = sub.add_parser("paper-order-sweep")
    for command in (paper_init, paper_status, paper_submit, paper_recover, paper_cancel, paper_sweep):
        command.add_argument("--ledger", type=Path, required=True)
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--policy-sha256", required=True)
    for command in (paper_submit, paper_recover, paper_cancel, paper_sweep):
        command.add_argument("--ledger-head", required=True)
    for command in (paper_init, paper_submit, paper_recover, paper_cancel, paper_sweep):
        command.add_argument("--authorize-paper-api", action="store_true", required=True)
    paper_submit.add_argument("--journal", type=Path, required=True)
    paper_submit.add_argument("--intent-seq", type=int, required=True)
    paper_submit.add_argument("--exit-limit", type=Decimal)
    paper_submit.add_argument("--authorize-paper-order", action="store_true", required=True)
    paper_cancel.add_argument("--client-id", required=True)
    for command in (paper_cancel, paper_sweep):
        command.add_argument("--authorize-paper-cancel", action="store_true", required=True)
    checkpoint_export = sub.add_parser("paper-checkpoint-export")
    checkpoint_accept = sub.add_parser("paper-checkpoint-accept")
    checkpoint_verify = sub.add_parser("paper-checkpoint-verify")
    for command in (checkpoint_export, checkpoint_accept, checkpoint_verify):
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--policy-sha256", required=True)
    checkpoint_export.add_argument("--ledger", type=Path, required=True)
    checkpoint_export.add_argument("--anchor-sequence", type=int, required=True)
    checkpoint_export.add_argument("--anchor-head", required=True)
    checkpoint_export.add_argument("--out", type=Path, required=True)
    checkpoint_accept.add_argument("--extension", type=Path, required=True)
    checkpoint_accept.add_argument("--extension-sha256", required=True)
    checkpoint_accept.add_argument("--witness-state", type=Path, required=True)
    checkpoint_accept.add_argument("--witness-key", type=Path, required=True)
    checkpoint_accept.add_argument("--previous-receipt-sha256", required=True)
    checkpoint_accept.add_argument("--out", type=Path, required=True)
    checkpoint_verify.add_argument("--receipt", type=Path, required=True)
    checkpoint_verify.add_argument("--receipt-sha256", required=True)
    checkpoint_verify.add_argument("--public-key-hex", required=True)
    recovery_audit = sub.add_parser("paper-recovery-audit")
    recovery_audit.add_argument("--ledger", type=Path, required=True)
    recovery_audit.add_argument("--policy", type=Path, required=True)
    recovery_audit.add_argument("--policy-sha256", required=True)
    recovery_audit.add_argument("--anchor-sequence", type=int, required=True)
    recovery_audit.add_argument("--anchor-head", required=True)
    recovery_audit.add_argument("--source-artifact", type=Path)
    recovery_audit.add_argument("--source-sha256")
    recovery = sub.add_parser("recover-paper-journal")
    recovery.add_argument("--journal", type=Path, required=True)
    recovery.add_argument("--out", type=Path, required=True)
    feature_report = sub.add_parser("paper-intent-features")
    feature_report.add_argument("--journal", type=Path, required=True)
    alternative_report = sub.add_parser("paper-intent-alternatives")
    alternative_report.add_argument("--journal", type=Path, required=True)
    labels = sub.add_parser("paper-outcome-labels")
    costs = sub.add_parser("paper-execution-costs")
    round_trip = sub.add_parser("paper-round-trip-reconcile")
    worker_calibration = sub.add_parser("paper-worker-calibration")
    reviewed = sub.add_parser("paper-verify-reviewed-outcomes")
    reviewed.add_argument("--draft", type=Path, required=True)
    reviewed.add_argument("--draft-sha256", required=True)
    cost_draft = sub.add_parser("paper-prepare-costs")
    cost_review = sub.add_parser("paper-verify-reviewed-costs")
    for command in (cost_draft, cost_review):
        command.add_argument("--coverage-source", type=Path)
        for name in ("outcome-draft", "cost-policy", "cost-source", "fee-source", "quote-source"):
            command.add_argument("--" + name, type=Path, required=True)
        for name in ("outcome-draft-sha256", "cost-policy-sha256", "cost-source-sha256"):
            command.add_argument("--" + name, required=True)
    cost_draft.add_argument("--out", type=Path, required=True)
    for name in ("cost-draft", "cost-export", "cost-collector-signature", "cost-reviewer-signature"):
        cost_review.add_argument("--" + name, type=Path, required=True)
    cost_review.add_argument("--cost-draft-sha256", required=True)
    normalize = sub.add_parser("paper-normalize-cost-source")
    for name in ("outcome-draft", "fee-source", "quote-source", "out"):
        normalize.add_argument("--" + name, type=Path, required=True)
    for name in ("outcome-draft-sha256", "fee-source-sha256", "quote-source-sha256",
                 "market-source-id", "through", "collected"):
        normalize.add_argument("--" + name, required=True)
    normalize.add_argument("--attest-complete-fees", action="store_true", required=True)
    normalize.add_argument("--coverage", type=Path)
    normalize.add_argument("--coverage-sha256")
    round_draft = sub.add_parser("paper-prepare-round-trip")
    round_review = sub.add_parser("paper-verify-reviewed-round-trip")
    for command in (round_draft, round_review):
        for name in ("outcome-draft", "opening-source", "activity-source", "fee-source",
                     "audit", "worker-config", "risk-policy", "ledger"):
            command.add_argument("--" + name, type=Path, required=True)
        for name in ("outcome-draft-sha256", "opening-source-sha256", "activity-source-sha256",
                     "worker-sha256", "ledger-head"):
            command.add_argument("--" + name, required=True)
    round_draft.add_argument("--out", type=Path, required=True)
    for name in ("round-trip-draft", "round-trip-export", "round-trip-collector-signature",
                 "round-trip-reviewer-signature"):
        round_review.add_argument("--" + name, type=Path, required=True)
    round_review.add_argument("--round-trip-draft-sha256", required=True)
    for command in (labels, costs, round_trip, worker_calibration, reviewed, cost_draft,
                    cost_review, normalize, round_draft, round_review):
        command.add_argument("--journal", type=Path, required=True)
        command.add_argument("--trust", type=Path, required=True)
        command.add_argument("--trust-sha256", required=True)
        command.add_argument("--export", type=Path, required=True)
        command.add_argument("--source-artifact", type=Path, required=True)
        command.add_argument("--collector-signature", type=Path, required=True)
        command.add_argument("--reviewer-signature", type=Path, required=True)
        command.add_argument("--as-of", required=True)
    worker_calibration.add_argument("--audit", type=Path, required=True)
    worker_calibration.add_argument("--worker-config", type=Path, required=True)
    worker_calibration.add_argument("--worker-sha256", required=True)
    worker_calibration.add_argument("--risk-policy", type=Path, required=True)
    worker_calibration.add_argument("--ledger", type=Path, required=True)
    worker_calibration.add_argument("--ledger-head", required=True)
    costs.add_argument("--cost-policy", type=Path, required=True)
    costs.add_argument("--cost-policy-sha256", required=True)
    costs.add_argument("--cost-export", type=Path, required=True)
    costs.add_argument("--market-artifact", type=Path, required=True)
    costs.add_argument("--cost-collector-signature", type=Path, required=True)
    costs.add_argument("--cost-reviewer-signature", type=Path, required=True)
    round_trip.add_argument("--round-trip-export", type=Path, required=True)
    round_trip.add_argument("--round-trip-artifact", type=Path, required=True)
    round_trip.add_argument("--round-trip-collector-signature", type=Path, required=True)
    round_trip.add_argument("--round-trip-reviewer-signature", type=Path, required=True)
    closeout = sub.add_parser("paper-research-closeout")
    for name in ("plan", "cohort", "inputs", "trust", "cost-policy", "quote-inputs"):
        closeout.add_argument("--" + name, type=Path, required=True)
    closeout.add_argument("--plan-sha256", required=True)
    closeout.add_argument("--as-of", required=True)
    adaptive = sub.add_parser("paper-adaptive-research")
    adaptive.add_argument("--plan", type=Path, required=True)
    adaptive.add_argument("--plan-sha256", required=True)
    adaptive.add_argument("--baseline-cohort", type=Path, required=True)
    adaptive.add_argument("--baseline-inputs", type=Path, required=True)
    adaptive.add_argument("--monitor-cohort", type=Path, required=True)
    adaptive.add_argument("--monitor-inputs", type=Path, required=True)
    adaptive.add_argument("--trust", type=Path, required=True)
    adaptive.add_argument("--cost-policy", type=Path, required=True)
    adaptive.add_argument("--economic-inputs", type=Path)
    adaptive.add_argument("--as-of", required=True)
    stats = sub.add_parser("paper-session-statistics")
    stats.add_argument("--cohort", type=Path, required=True)
    stats.add_argument("--cohort-sha256", required=True)
    stats.add_argument("--inputs", type=Path, required=True)
    stats.add_argument("--trust", type=Path, required=True)
    stats.add_argument("--cost-policy", type=Path, required=True)
    stats.add_argument("--as-of", required=True)
    reserve = sub.add_parser("paper-study-reserve")
    assess = sub.add_parser("paper-study-assess")
    finalize = sub.add_parser("paper-study-finalize")
    registry = sub.add_parser("paper-study-status")
    dossier = sub.add_parser("paper-study-dossier")
    for command in (reserve, assess, finalize, registry, dossier):
        command.add_argument("--registry", type=Path, required=True)
        command.add_argument("--root-sha256", required=True)
        command.add_argument("--ledger-chain-sha256", required=True)
    for command in (reserve, assess, finalize):
        command.add_argument("--root", type=Path, required=True)
        command.add_argument("--study", type=Path, required=True)
        command.add_argument("--study-sha256", required=True)
        command.add_argument("--inputs", type=Path, required=True)
    dossier.add_argument("--study-sha256", required=True)
    for command in (reserve, finalize):
        command.add_argument("--approval", type=Path, required=True)
        command.add_argument("--signature", type=Path, required=True)
    for command in (assess, finalize):
        command.add_argument("--as-of", required=True)
    rp = sub.add_parser("replay")
    rp.add_argument("--date")
    rp.add_argument("--input", type=Path, default=REPLAY_FIXTURE)
    rp.add_argument("--out", type=Path)
    lt = sub.add_parser("latch")
    lt_sub = lt.add_subparsers(dest="latch_command", required=True)
    lt_sub.add_parser("status")
    clear = lt_sub.add_parser("clear")
    clear.add_argument("--operator", required=True)
    clear.add_argument("--reason", required=True)
    trip = lt_sub.add_parser("trip")
    trip.add_argument("--reason", required=True)
    pull = sub.add_parser("pull")
    pull.add_argument("--dataset", required=True)
    pull.add_argument("--schema", required=True)
    pull.add_argument("--symbols", required=True, help="comma separated")
    pull.add_argument("--start", required=True)
    pull.add_argument("--end", required=True)
    pull.add_argument("--estimate", action="store_true")
    pull.add_argument("--approve-cost", action="store_true")
    pull.add_argument("--out", type=Path)
    from .paper_checkpoint_cli import (
        dispatch_checkpoint_command,
        register_checkpoint_commands,
    )
    from .paper_diagnostics_cli import register_diagnostics_parser, run_diagnostics
    from .paper_evidence_cli import register_evidence_commands, run_evidence_command

    register_checkpoint_commands(sub)
    register_evidence_commands(sub)
    register_diagnostics_parser(sub)
    assurance = sub.add_parser("paper-assurance-case")
    assurance.add_argument("--case", type=Path, required=True)
    assurance.add_argument("--case-sha256", required=True)
    assurance.add_argument("--as-of", required=True)
    assurance.add_argument("--out", type=Path)
    runtime_lab = sub.add_parser("paper-runtime-lab")
    runtime_lab.add_argument("--out", "--output", dest="out", type=Path)
    from .aegis_cli import register_aegis, run_aegis

    register_aegis(sub)
    args = parser.parse_args(argv)

    aegis_result = run_aegis(args)
    if aegis_result is not None:
        return aegis_result

    checkpoint_result = dispatch_checkpoint_command(args)
    if checkpoint_result is not None:
        return checkpoint_result
    evidence_result = run_evidence_command(args)
    if evidence_result is not None:
        return evidence_result
    if args.command in {"paper-research-diagnostics", "paper-evidence-acquisition-plan"}:
        return run_diagnostics(args)
    if args.command == "paper-assurance-case":
        try:
            from .paper_assurance_case import run_assurance_command
        except ImportError:
            _print({"ok": False, "reason": "paper_evidence_dependency_required"})
            return 1
        assurance_result = run_assurance_command(args)
        assert assurance_result is not None
        return assurance_result
    if args.command == "paper-runtime-lab":
        from .paper_artifact_io import publish_private_artifact
        from .paper_runtime_lab import run_paper_runtime_lab
        from .provenance import canonical_json

        try:
            lab_report = run_paper_runtime_lab()
            encoded = canonical_json(lab_report)
            if args.out is not None:
                publish_private_artifact(args.out, encoded.encode())
            print(encoded)
            return 0 if lab_report.passed else 1
        except (ValueError, OSError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1

    if args.command == "paper-feed-probe":
        from .databento_feed import DatabentoLiveClient

        try:
            probe_report = asyncio.run(_probe_live_quote(
                DatabentoLiveClient(), args.symbol.upper(), args.timeout,
            ))
        except Exception as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1
        _print(probe_report)
        return 0
    if args.command in (
        "paper-study-reserve", "paper-study-assess", "paper-study-finalize",
        "paper-study-status", "paper-study-dossier",
    ):
        import sqlite3
        from dataclasses import asdict

        from .paper_qualification import (
            PaperQualificationError,
            assess_paper_study,
            finalize_paper_study,
            reserve_paper_study,
        )
        from .research_hypothesis_memory import (
            prospective_registry_status,
            read_finalized_paper_dossier,
        )
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            if args.command == "paper-study-status":
                _print(asdict(prospective_registry_status(
                    args.registry, root_sha256=args.root_sha256,
                    expected_chain_hash=args.ledger_chain_sha256,
                )))
                return 0
            if args.command == "paper-study-dossier":
                _print(read_finalized_paper_dossier(
                    args.registry, study_sha256=args.study_sha256,
                    root_sha256=args.root_sha256, expected_chain_hash=args.ledger_chain_sha256,
                ))
                return 0
            if args.command == "paper-study-reserve":
                _print(asdict(reserve_paper_study(
                    registry_path=args.registry, root_path=args.root,
                    root_sha256=args.root_sha256, study_path=args.study,
                    study_sha256=args.study_sha256, inputs_path=args.inputs,
                    expected_chain_hash=args.ledger_chain_sha256,
                    approval_path=args.approval, signature_path=args.signature,
                )))
                return 0
            cutoff = datetime.fromisoformat(args.as_of)
            if cutoff.tzinfo is None or cutoff > datetime.now(UTC):
                raise PaperQualificationError("invalid_or_future_study_cutoff")
            if args.command == "paper-study-finalize":
                _print(asdict(finalize_paper_study(
                    registry_path=args.registry, root_path=args.root,
                    root_sha256=args.root_sha256, study_path=args.study,
                    study_sha256=args.study_sha256, inputs_path=args.inputs,
                    expected_chain_hash=args.ledger_chain_sha256, as_of=cutoff,
                    approval_path=args.approval, signature_path=args.signature,
                )))
                return 0
            study_report = assess_paper_study(
                registry_path=args.registry, root_path=args.root,
                root_sha256=args.root_sha256, study_path=args.study,
                study_sha256=args.study_sha256, inputs_path=args.inputs,
                expected_chain_hash=args.ledger_chain_sha256, as_of=cutoff,
            )
            _print(asdict(study_report))
            return 0 if study_report.status == "READY_FOR_INDEPENDENT_PAPER_REVIEW" else 1
        except PaperQualificationError as exc:
            _print({"ok": False, "reason": str(exc)})
            return 1
        except (OSError, ValueError, ImportError, JournalError, CalendarNotCovered,
                sqlite3.Error) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
    if args.command == "paper-research-closeout":
        from dataclasses import asdict

        from .paper_research_closeout import evaluate_closeout
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            closeout_report = evaluate_closeout(
                plan_path=args.plan, plan_pin=args.plan_sha256, cohort_path=args.cohort,
                inputs_path=args.inputs, trust_path=args.trust, cost_policy_path=args.cost_policy,
                quote_inputs=args.quote_inputs, as_of=datetime.fromisoformat(args.as_of),
            )
            _print(asdict(closeout_report))
            return 0 if closeout_report.evaluated_fill_targets else 1
        except (OSError, ValueError, ImportError, JournalError, CalendarNotCovered, KeyError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authority": "RESEARCH_ONLY"})
            return 1
    if args.command == "paper-adaptive-research":
        from dataclasses import asdict

        from .paper_adaptive_research import evaluate_adaptive_research
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            adaptive_report = evaluate_adaptive_research(
                plan_path=args.plan, plan_pin=args.plan_sha256,
                baseline_cohort=args.baseline_cohort, baseline_inputs=args.baseline_inputs,
                monitor_cohort=args.monitor_cohort, monitor_inputs=args.monitor_inputs,
                trust_path=args.trust, cost_policy=args.cost_policy,
                economic_inputs=args.economic_inputs, as_of=datetime.fromisoformat(args.as_of),
            )
            _print(asdict(adaptive_report))
            return 0 if (
                adaptive_report.historical_research_recommendation == "RESEARCH_CANDIDATE_ONLY"
                and adaptive_report.execution_decay.status == "NO_ALARM_NOT_PROOF_OF_HEALTH"
                and adaptive_report.economic_decay.status == "NO_ALARM_NOT_PROOF_OF_HEALTH"
            ) else 1
        except (OSError, ValueError, ImportError, JournalError, CalendarNotCovered) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authority": "RESEARCH_ONLY"})
            return 1
    if args.command == "paper-session-statistics":
        from dataclasses import asdict

        from .paper_session_statistics import evaluate_paper_session_cohort
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            cohort_report = evaluate_paper_session_cohort(
                cohort_path=args.cohort, expected_cohort_sha256=args.cohort_sha256,
                inputs_path=args.inputs, trust_path=args.trust, cost_policy_path=args.cost_policy,
                as_of=datetime.fromisoformat(args.as_of),
            )
        except (OSError, JournalError, ValueError, ImportError, CalendarNotCovered) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
        _print(asdict(cohort_report))
        return 0 if (
            cohort_report.primary.status == "BOUNDED_RESEARCH_SUPPORT"
            and cohort_report.chase.status == "BOUNDED_RESEARCH_SUPPORT"
            and cohort_report.regime_robustness == "DESCRIPTIVE_STRESS_OK"
        ) else 1
    if args.command in (
        "paper-outcome-labels", "paper-execution-costs", "paper-round-trip-reconcile",
        "paper-worker-calibration", "paper-verify-reviewed-outcomes",
        "paper-prepare-costs", "paper-verify-reviewed-costs", "paper-normalize-cost-source",
        "paper-prepare-round-trip", "paper-verify-reviewed-round-trip",
    ):
        from dataclasses import asdict

        from .counterfactual import compare_paper_no_chase
        from .execution_attribution import build_paper_execution_cost_report
        from .execution_meta_labels import PaperOutcomeAdmission
        from .reconciliation import reconcile_paper_round_trips
        from .session_service import JournalError

        def read_signature(path: Path) -> str:
            with path.open(encoding="utf-8") as handle:
                return handle.read(257).strip()

        try:
            admission = PaperOutcomeAdmission(
                args.journal, args.trust, args.trust_sha256, args.export, args.source_artifact,
                read_signature(args.collector_signature), read_signature(args.reviewer_signature),
                datetime.fromisoformat(args.as_of),
            )
            if args.command == "paper-normalize-cost-source":
                from .paper_source_normalization import normalize_cost_sources

                normalized = normalize_cost_sources(
                    admission, outcome_draft=args.outcome_draft,
                    outcome_draft_pin=args.outcome_draft_sha256,
                    fee_path=args.fee_source, fee_pin=args.fee_source_sha256,
                    quote_path=args.quote_source, quote_pin=args.quote_source_sha256,
                    market_source_id=args.market_source_id,
                    through=datetime.fromisoformat(args.through),
                    collected=datetime.fromisoformat(args.collected), output=args.out,
                    coverage=args.coverage, coverage_pin=args.coverage_sha256,
                )
                _print(asdict(normalized))
                return 0
            if args.command in ("paper-prepare-round-trip", "paper-verify-reviewed-round-trip"):
                from .paper_round_trip_draft import prepare_round_trip, verify_round_trip

                if args.command == "paper-prepare-round-trip":
                    round_receipt = prepare_round_trip(
                        admission, output=args.out, outcome_draft=args.outcome_draft,
                        outcome_draft_pin=args.outcome_draft_sha256,
                        opening_source=args.opening_source, opening_pin=args.opening_source_sha256,
                        activity_source=args.activity_source,
                        activity_pin=args.activity_source_sha256,
                        fee_source=args.fee_source, audit=args.audit,
                        worker_config=args.worker_config,
                        worker_pin=args.worker_sha256, risk_path=args.risk_policy,
                        ledger_path=args.ledger, ledger_head=args.ledger_head,
                    )
                    _print(asdict(round_receipt))
                    return 0
                reviewed_round = verify_round_trip(
                    admission, draft=args.round_trip_draft, draft_pin=args.round_trip_draft_sha256,
                    reviewed=args.round_trip_export,
                    collector_signature=read_signature(args.round_trip_collector_signature),
                    reviewer_signature=read_signature(args.round_trip_reviewer_signature),
                    outcome_draft=args.outcome_draft, outcome_draft_pin=args.outcome_draft_sha256,
                    opening_source=args.opening_source, opening_pin=args.opening_source_sha256,
                    activity_source=args.activity_source, activity_pin=args.activity_source_sha256,
                    fee_source=args.fee_source, audit=args.audit, worker_config=args.worker_config,
                    worker_pin=args.worker_sha256, risk_path=args.risk_policy,
                    ledger_path=args.ledger, ledger_head=args.ledger_head,
                )
                _print(asdict(reviewed_round))
                return 1 if reviewed_round.blockers else 0
            if args.command in ("paper-prepare-costs", "paper-verify-reviewed-costs"):
                from .paper_cost_draft import prepare_cost_draft, verify_cost_draft

                if args.command == "paper-prepare-costs":
                    cost_draft_receipt = prepare_cost_draft(
                        admission, outcome_draft=args.outcome_draft,
                        outcome_draft_pin=args.outcome_draft_sha256,
                        cost_policy=args.cost_policy, cost_policy_pin=args.cost_policy_sha256,
                        source=args.cost_source, source_pin=args.cost_source_sha256,
                        fee_source=args.fee_source, quote_source=args.quote_source,
                        coverage_source=args.coverage_source, output=args.out,
                    )
                    _print(asdict(cost_draft_receipt))
                    return 1 if cost_draft_receipt.withheld else 0
                reviewed_cost = verify_cost_draft(
                    admission, outcome_draft=args.outcome_draft,
                    outcome_draft_pin=args.outcome_draft_sha256,
                    cost_policy=args.cost_policy, cost_policy_pin=args.cost_policy_sha256,
                    source=args.cost_source, source_pin=args.cost_source_sha256,
                    fee_source=args.fee_source, quote_source=args.quote_source,
                    coverage_source=args.coverage_source,
                    draft=args.cost_draft, draft_pin=args.cost_draft_sha256,
                    reviewed=args.cost_export,
                    collector_signature=read_signature(args.cost_collector_signature),
                    reviewer_signature=read_signature(args.cost_reviewer_signature),
                )
                _print(asdict(reviewed_cost))
                return 1 if reviewed_cost.blockers else 0
            if args.command == "paper-verify-reviewed-outcomes":
                from .paper_evidence_collector import verify_reviewed_outcomes

                review_report = verify_reviewed_outcomes(
                    admission, draft_path=args.draft, draft_pin=args.draft_sha256,
                )
                _print(asdict(review_report))
                return 1 if review_report.extra_feature_ids or review_report.feature_refusals else 0
            if args.command == "paper-worker-calibration":
                from .paper_worker_calibration import calibrate_paper_worker

                calibration = calibrate_paper_worker(
                    admission, audit_path=args.audit, authorization_path=args.worker_config,
                    authorization_pin=args.worker_sha256, risk_path=args.risk_policy,
                    ledger_path=args.ledger, final_head=args.ledger_head,
                )
                _print(asdict(calibration))
                return 1 if calibration.blockers else 0
            if args.command == "paper-outcome-labels":
                _print(asdict(admission.verify()))
                return 0
            if args.command == "paper-round-trip-reconcile":
                round_trip_report = reconcile_paper_round_trips(
                    admission, supplement_path=args.round_trip_export,
                    source_artifact_path=args.round_trip_artifact,
                    collector_signature=read_signature(args.round_trip_collector_signature),
                    reviewer_signature=read_signature(args.round_trip_reviewer_signature),
                )
                _print(asdict(round_trip_report))
                return 1 if round_trip_report.blockers else 0
            cost_report = build_paper_execution_cost_report(
                admission, cost_policy_path=args.cost_policy,
                expected_policy_sha256=args.cost_policy_sha256,
                cost_export_path=args.cost_export, market_artifact_path=args.market_artifact,
                collector_signature=read_signature(args.cost_collector_signature),
                reviewer_signature=read_signature(args.cost_reviewer_signature),
            )
            _print({
                "cost_attribution": asdict(cost_report),
                "path_conditional_no_chase": asdict(compare_paper_no_chase(cost_report)),
            })
            return 1 if cost_report.blockers else 0
        except (OSError, JournalError, ValueError, ImportError, KeyError, TypeError) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
    if args.command in ("paper-intent-features", "paper-intent-alternatives"):
        from dataclasses import asdict

        from .causal_features import load_paper_intent_features
        from .counterfactual import compare_paper_intent_alternatives
        from .session_service import JournalError

        try:
            if args.command == "paper-intent-features":
                _print(asdict(load_paper_intent_features(args.journal)))
            else:
                _print(asdict(compare_paper_intent_alternatives(args.journal)))
        except (OSError, JournalError, ValueError) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
        return 0
    if args.command in (
        "paper-checkpoint-export", "paper-checkpoint-accept", "paper-checkpoint-verify",
    ):
        import hashlib
        import sqlite3
        from dataclasses import asdict

        from .delivery import PaperDeliveryLedger
        from .execution_meta_labels import _bounded_bytes
        from .paper_checkpoint_witness import accept_file, export_extension, verify_receipt
        from .paper_venue import load_paper_risk_policy

        try:
            witness_policy = load_paper_risk_policy(args.policy, args.policy_sha256)
            if args.command == "paper-checkpoint-export":
                extension_pin = export_extension(
                    ledger=PaperDeliveryLedger(args.ledger, witness_policy),
                    anchor_sequence=args.anchor_sequence, anchor_head=args.anchor_head,
                    output=args.out,
                )
                _print({"extension_sha256": extension_pin, "authorizes_orders": False})
            elif args.command == "paper-checkpoint-accept":
                witness_receipt = accept_file(
                    extension=args.extension, extension_pin=args.extension_sha256,
                    state_path=args.witness_state, policy=witness_policy,
                    key_path=args.witness_key,
                    expected_previous_receipt=args.previous_receipt_sha256, output=args.out,
                )
                _print(asdict(witness_receipt))
            else:
                receipt_raw = _bounded_bytes(args.receipt, 65536)
                if hashlib.sha256(receipt_raw).hexdigest() != args.receipt_sha256:
                    raise ValueError("witness receipt pin mismatch")
                _print(asdict(verify_receipt(
                    receipt_raw, public_key=bytes.fromhex(args.public_key_hex),
                    policy=witness_policy,
                )))
            return 0
        except (OSError, ValueError, ImportError, sqlite3.Error, KeyError, TypeError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1
    if args.command == "paper-recovery-audit":
        import sqlite3
        from dataclasses import asdict
        from decimal import InvalidOperation

        from .paper_recovery_audit import audit_paper_recovery
        from .paper_venue import load_paper_risk_policy
        from .session_calendar import CalendarNotCovered

        try:
            recovery_policy = load_paper_risk_policy(args.policy, args.policy_sha256)
            recovery_report = audit_paper_recovery(
                ledger_path=args.ledger, policy=recovery_policy,
                anchor_sequence=args.anchor_sequence, anchor_head=args.anchor_head,
                source=args.source_artifact, source_pin=args.source_sha256,
            )
            _print(asdict(recovery_report))
            return 1 if recovery_report.blockers else 0
        except (OSError, ValueError, CalendarNotCovered, sqlite3.Error, InvalidOperation,
                KeyError, TypeError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "resume_authorized": False})
            return 1
    if args.command == "recover-paper-journal":
        from .recovery import recover_paper_session_journal
        from .session_service import JournalError

        try:
            report = recover_paper_session_journal(args.journal, args.out)
        except (OSError, JournalError, ValueError) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
        _print(report)
        return 0
    if args.command == "paper-campaign-check":
        from dataclasses import asdict

        from .paper_campaign_probe import probe_campaign
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            campaign_report = probe_campaign(
                worker_config=args.worker_config, worker_pin=args.worker_sha256,
                risk_path=args.risk_policy, ledger_path=args.ledger,
                latch_path=latch_path(), samples=args.samples, pre_open=args.pre_open,
            )
            _print(asdict(campaign_report))
            return 1 if campaign_report.blockers else 0
        except (OSError, ValueError, JournalError, CalendarNotCovered) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1
    if args.command == "paper-campaign-report":
        import sqlite3
        from dataclasses import asdict
        from decimal import InvalidOperation

        from .paper_campaign_report import build_campaign_report
        from .session_service import JournalError

        try:
            ops_summary = build_campaign_report(
                journal=args.journal, audit_path=args.audit, worker_config=args.worker_config,
                worker_pin=args.worker_sha256, risk_path=args.risk_policy,
                ledger_path=args.ledger, ledger_head=args.ledger_head,
            )
            _print(asdict(ops_summary))
            return 1 if ops_summary.blockers else 0
        except (OSError, ValueError, JournalError, sqlite3.Error, InvalidOperation, KeyError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1
    if args.command in ("paper-collect-venue", "paper-prepare-outcomes"):
        import sqlite3
        from dataclasses import asdict
        from decimal import InvalidOperation

        from .paper_evidence_collector import collect_venue_artifact, prepare_outcome_draft
        from .paper_venue import load_paper_risk_policy
        from .session_calendar import CalendarNotCovered
        from .session_service import JournalError

        try:
            if args.command == "paper-collect-venue":
                capture_policy = load_paper_risk_policy(args.policy, args.policy_sha256)
                capture_receipt = collect_venue_artifact(
                    account_id=capture_policy.account_id, session_date=capture_policy.session_date,
                    output=args.out, opening=args.pre_open,
                )
                _print(asdict(capture_receipt))
                return 1 if capture_receipt.blockers else 0
            draft_receipt = prepare_outcome_draft(
                journal=args.journal, audit_path=args.audit, worker_config=args.worker_config,
                worker_pin=args.worker_sha256, risk_path=args.risk_policy,
                ledger_path=args.ledger, ledger_head=args.ledger_head, trust_path=args.trust,
                trust_pin=args.trust_sha256, source=args.source_artifact,
                source_pin=args.source_sha256, output=args.out,
            )
            _print(asdict(draft_receipt))
            return 0
        except (OSError, ValueError, JournalError, CalendarNotCovered, sqlite3.Error,
                InvalidOperation, KeyError, TypeError) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False})
            return 1
    if args.command == "paper-capture-benchmark":
        from dataclasses import asdict

        from .hot_path_benchmark import benchmark_paper_capture

        try:
            benchmark = benchmark_paper_capture(
                samples=args.samples, batch=args.batch, producer_rate=args.rate,
                workspace=args.workspace,
            )
            _print(asdict(benchmark))
            return 1 if benchmark.failures else 0
        except (OSError, ValueError) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
    if args.command in (
        "paper-order-init", "paper-order-status", "paper-order-submit",
        "paper-order-recover", "paper-order-cancel", "paper-order-sweep",
    ):
        import sqlite3
        from dataclasses import asdict
        from decimal import InvalidOperation

        from .delivery import PaperDeliveryError, PaperDeliveryLedger
        from .paper_venue import (
            AlpacaEquityPaperVenue,
            cancel_paper_order,
            dispatch_paper_intent,
            load_paper_risk_policy,
            recover_paper_orders,
            sweep_overdue_paper_orders,
        )
        from .session_service import JournalError

        try:
            risk = load_paper_risk_policy(args.policy, args.policy_sha256)
            ledger = PaperDeliveryLedger(args.ledger, risk)
            if args.command == "paper-order-status":
                paper_report = ledger.status()
            else:
                venue = AlpacaEquityPaperVenue(risk.account_id)
                if args.command == "paper-order-init":
                    paper_report = ledger.initialize(
                        venue.snapshot(risk.session_date), now=datetime.now(UTC),
                    )
                elif args.command == "paper-order-submit":
                    paper_report = dispatch_paper_intent(
                        ledger, venue, journal=args.journal, seq=args.intent_seq,
                        expected_head=args.ledger_head, latch_path=latch_path(),
                        exit_limit=args.exit_limit,
                    )
                elif args.command == "paper-order-cancel":
                    paper_report = cancel_paper_order(
                        ledger, venue, client_id=args.client_id, expected_head=args.ledger_head,
                    )
                elif args.command == "paper-order-sweep":
                    paper_report = sweep_overdue_paper_orders(
                        ledger, venue, expected_head=args.ledger_head,
                    )
                else:
                    paper_report = recover_paper_orders(
                        ledger, venue, expected_head=args.ledger_head,
                    )
            _print(asdict(paper_report))
            return 1 if paper_report.blockers else 0
        except PaperDeliveryError as exc:
            _print({"ok": False, "reason": str(exc), "authority": "PAPER_ONLY"})
            return 1
        except (OSError, ValueError, KeyError, TypeError, JournalError,
                InvalidOperation, sqlite3.Error) as exc:
            _print({"ok": False, "reason": type(exc).__name__, "authority": "PAPER_ONLY"})
            return 1
    if args.command in ("paper-market-replay", "paper-market-stress"):
        from dataclasses import asdict
        from decimal import InvalidOperation

        from .paper_equity import equity_execution_stress, replay_equity_market_journal
        from .session_service import JournalError

        try:
            if args.command == "paper-market-stress":
                stress_report = equity_execution_stress(args.journal)
                _print(asdict(stress_report))
                return 1 if any(row.blockers for row in stress_report.scenarios) else 0
            result = replay_equity_market_journal(
                args.recovered or args.journal, recovered=args.recovered is not None,
            )
        except (OSError, ValueError, JournalError, InvalidOperation, KeyError, TypeError) as exc:
            _print({"ok": False, "reason": type(exc).__name__})
            return 1
        _print(asdict(result))
        return 1 if result.blockers else 0
    if args.command == "verify-paper-journal":
        from .session_service import JournalError, verify_paper_journal

        try:
            receipt = verify_paper_journal(args.journal)
        except JournalError as exc:
            _print({"ok": False, "reason": str(exc)})
            return 1
        _print({"ok": True, "receipt": receipt, "certifies_fills": False})
        return 0
    if args.command == "replay":
        text = replay_csv(args.input, only_date=args.date)
        if args.out:
            args.out.write_text(text, encoding="utf-8", newline="")
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "latch":
        latch = open_latch()
        if args.latch_command == "clear":
            state = latch.clear_no_trade(
                EXECUTION_COMPONENT, operator=args.operator, reason=args.reason
            )
        elif args.latch_command == "trip":
            state = latch.trip_no_trade(EXECUTION_COMPONENT, reason=args.reason, actor="operator-cli")
        else:
            state = latch.state(EXECUTION_COMPONENT)
        _print(
            {
                "component": EXECUTION_COMPONENT,
                "mode": state.mode.value,
                "reason": state.reason,
                "updated_by": state.updated_by,
                "updated_ts_utc": state.updated_ts_utc,
            }
        )
        return 0
    if args.command == "preflight":
        results, market_open = preflight_checks()
        _print([{"check": r.name, "ok": r.ok, "detail": r.detail} for r in results])
        if not market_open:
            return 0 if all(r.ok for r in results) else 1
        return 0 if all(r.ok for r in results) else 1
    if args.command == "pull":
        from .databento_feed import CostGuardRefused, PullRequest, guarded_pull, historical_client

        request = PullRequest(
            args.dataset, args.schema, tuple(args.symbols.split(",")), args.start, args.end
        )
        sink = None
        if args.out is not None:
            out_path: Path = args.out

            def sink(data: object) -> None:
                data.to_file(str(out_path))  # type: ignore[attr-defined]

        try:
            decision = guarded_pull(
                historical_client(),
                request,
                approve_cost=args.approve_cost,
                estimate_only=args.estimate,
                sink=sink,
            )
        except CostGuardRefused as exc:
            print(str(exc), file=sys.stderr)
            return 3
        _print(
            {
                "estimated_cost_usd": str(decision.estimated_cost_usd),
                "cap_usd": str(DATABENTO_COST_CAP_USD),
                "approved": decision.approved,
                "executed": decision.executed,
            }
        )
        return 0
    if args.command == "run-session":
        return asyncio.run(_run_session(args))
    return 2


def decimal_or_none(value: str | None) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def _utc_now() -> datetime:
    return datetime.now(UTC)
