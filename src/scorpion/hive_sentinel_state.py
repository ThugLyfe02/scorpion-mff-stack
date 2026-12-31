"""Private host-state primitives for an authorized, capture-only receiver."""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

_PHASES = frozenset({"STARTING", "CAPTURING", "RECOVERING", "HALTED", "STOPPED"})


def private_directory(path: Path) -> Path:
    path = path.absolute()
    if path.is_symlink() or not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError("existing private state directory (0700) required")
    return path


@contextmanager
def receiver_lease(directory: Path) -> Iterator[None]:
    """One local receiver per state directory; not a cross-host lease."""
    path = private_directory(directory) / "receiver.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_mode & 0o077:
            raise ValueError("private lock required")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@dataclass(slots=True)
class RecoveryBudget:
    limit: int = 5
    window_seconds: float = 3600.0
    attempts: deque[float] = field(default_factory=deque)

    def next_delay(self, reason: str, now: float, *, gap_recorded: bool) -> float | None:
        """Only a known disconnect with a durable gap permits bounded recovery."""
        if reason != "disconnect" or not gap_recorded:
            return None
        if self.limit < 1 or self.window_seconds <= 0:
            raise ValueError("invalid recovery budget")
        while self.attempts and now - self.attempts[0] >= self.window_seconds:
            self.attempts.popleft()
        if len(self.attempts) >= self.limit:
            return None
        self.attempts.append(now)
        return min(60.0, 2.0 ** len(self.attempts))


@dataclass(frozen=True, slots=True)
class Health:
    phase: str
    observed: datetime
    accepted: int
    duplicates: int
    rejected: int

    def __post_init__(self) -> None:
        if self.phase not in _PHASES or self.observed.utcoffset() is None:
            raise ValueError("invalid health state")
        if any(type(n) is not int or n < 0 for n in (
            self.accepted, self.duplicates, self.rejected
        )):
            raise ValueError("invalid counters")

    def write(self, directory: Path) -> None:
        """Atomic replacement, including directory fsync; no source content or secrets."""
        directory = private_directory(directory)
        payload = {
            "phase": self.phase,
            "observed": self.observed.astimezone(UTC).isoformat(),
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "rejected": self.rejected,
            "authority": "CAPTURE_ONLY",
            "coverage": "UNPROVEN",
        }
        fd, name = tempfile.mkstemp(prefix=".health-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, directory / "health.json")
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            Path(name).unlink(missing_ok=True)


def heartbeat_healthy(directory: Path, now: datetime, max_age: timedelta) -> bool:
    """External observer: process alive does not prove coverage or trade readiness."""
    if now.utcoffset() is None or max_age <= timedelta(0):
        raise ValueError("invalid heartbeat observation")
    try:
        path = private_directory(directory) / "health.json"
        if path.is_symlink() or path.stat().st_size > 4096:
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        observed = datetime.fromisoformat(data["observed"])
        return (
            data["phase"] == "CAPTURING"
            and data["authority"] == "CAPTURE_ONLY"
            and data["coverage"] == "UNPROVEN"
            and observed.utcoffset() is not None
            and timedelta(0) <= now - observed <= max_age
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def assert_clean_launch(directory: Path) -> None:
    """Refuse relaunch after an unreviewed fault or missing prior state.

    This is a local crash/permission interlock, not a provider authorization
    mechanism or a tamper-proof approval record. Caller must hold the lease.
    """
    directory = private_directory(directory)
    heartbeat = directory / "health.json"
    journal = directory / "receipts.db"
    if heartbeat.is_symlink():
        raise ValueError("unsafe prior health state")
    if not heartbeat.exists():
        if journal.exists() or journal.is_symlink():
            raise ValueError("prior journal without health state requires review")
        return
    try:
        if (
            not heartbeat.is_file() or heartbeat.stat().st_mode & 0o077
            or heartbeat.stat().st_size > 4096
        ):
            raise ValueError("unsafe prior health state")
        data = json.loads(heartbeat.read_text(encoding="utf-8"))
        if data["authority"] != "CAPTURE_ONLY" or data["coverage"] != "UNPROVEN":
            raise ValueError("invalid prior authority or coverage")
        previous = Health(
            data["phase"], datetime.fromisoformat(data["observed"]),
            data["accepted"], data["duplicates"], data["rejected"],
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("invalid prior health state requires review") from None
    if previous.phase != "STOPPED":
        raise ValueError("unclean or halted prior session requires operator review")
