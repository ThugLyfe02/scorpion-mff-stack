"""Separate process: heartbeat assertion without touching the Discord or broker APIs."""
from datetime import UTC, datetime, timedelta
from os import environ
from pathlib import Path

from .hive_sentinel_state import heartbeat_healthy


def main() -> None:
    path = Path(environ["SCORPION_HIVE_STATE_DIR"])
    raise SystemExit(0 if heartbeat_healthy(path, datetime.now(UTC), timedelta(seconds=15)) else 1)


if __name__ == "__main__":
    main()
