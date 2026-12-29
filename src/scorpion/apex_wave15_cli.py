"""Private Wave XV agentic futures research, never order or acquisition authority."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_attestation import MAX_MS, TrustKey
from .apex_futures import integer
from .apex_futures_cli import _read
from .apex_research_agent import Campaign, Task, initialize, inspect, result, review_task, step
from .apex_wave5_cli import _claim, _scope
from .provenance import canonical_json


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path, input_root: Path | None, now_ms: int) -> object:
    common = {"campaign", "seal", "reviewer_key"}
    extra = {"init": set(), "inspect": set(), "step": set(), "result": {"task"},
             "review": {"task", "accept", "claim"}, "drain": {"max_steps"}}
    _scope(data, common | extra[mode])
    raw = dict(data["campaign"])
    campaign = Campaign(tasks=tuple(Task(**dict(t, depends=tuple(t["depends"])))
                                    for t in raw.pop("tasks")), **raw)
    seal, custodian = _claim(data["seal"], keys)
    reviewer = keys[data["reviewer_key"]]
    if mode in ("step", "drain"):
        if input_root is None or not input_root.is_dir():
            raise ValueError("explicit private task input root required")
        limit = integer(data["max_steps"], 1, 16) if mode == "drain" else 1
        queue = inspect(journal, campaign, seal, custodian, reviewer, keys, now_ms)
        for _ in range(limit):
            if queue.next_task is None:
                break
            queue = step(journal, campaign, seal, custodian, reviewer, keys, input_root,
                         time.time_ns()//1_000_000, lambda: time.time_ns()//1_000_000)
        return queue
    if input_root is not None:
        raise ValueError("input root only used for step")
    if mode == "init":
        if not seal.signed_ms <= now_ms < campaign.expires_ms:
            raise ValueError("campaign not current")
        initialize(journal, campaign, seal, custodian, reviewer, keys)
    if mode == "result":
        return result(journal, campaign, seal, custodian, reviewer, keys, data["task"], now_ms)
    if mode == "review":
        claim, key = _claim(data["claim"], keys)
        if key != reviewer:
            raise ValueError("independent research reviewer mismatch")
        return review_task(journal, campaign, seal, custodian, reviewer, keys,
                           data["task"], data["accept"], claim, now_ms)
    return inspect(journal, campaign, seal, custodian, reviewer, keys, now_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "inspect", "step", "drain", "result", "review"))
    for option in ("input", "trust", "out", "journal"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--input-root", type=Path)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research-only scope")
    trust = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(trust, {"keys"})
    keys: dict[str, TrustKey] = {}
    for raw in trust["keys"]:
        key = TrustKey(**raw)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust identity")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    now = time.time_ns()//1_000_000
    if not 1 <= now <= MAX_MS:
        raise ValueError("operator clock")
    report = execute(args.mode, data, keys, args.journal, args.input_root, now)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
