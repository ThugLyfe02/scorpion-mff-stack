"""Offline anchor verification, guarded research, memory and replay challenges."""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .apex_agent_memory import (
    Anchor,
    EvidenceCampaign,
    SignedAnchor,
    memory,
    prioritize,
    snapshot,
    verify_chain,
)
from .apex_attestation import Claim, TrustKey
from .apex_futures_cli import _read
from .apex_research_agent import (
    Campaign,
    Outcome,
    Queue,
    Task,
    _result_digest,
    inspect,
    run_task,
    step,
)
from .apex_research_resources import Policy as ResourcePolicy
from .apex_research_resources import profile
from .apex_wave5_cli import _claim, _scope
from .provenance import canonical_json, stable_hash


def bundle(data: dict[str, Any], keys: dict[str, TrustKey]) -> EvidenceCampaign:
    _scope(data, {"campaign", "seal", "reviewer_key", "observer_key", "chain"})
    raw = dict(data["campaign"])
    c = Campaign(tasks=tuple(Task(**dict(t, depends=tuple(t["depends"])))
                             for t in raw.pop("tasks")), **raw)
    seal, custodian = _claim(data["seal"], keys)
    chain = []
    for item in data["chain"]:
        _scope(item, {"anchor", "claim"})
        a = dict(item["anchor"])
        anchor = Anchor(outcomes=tuple(Outcome(**o) for o in a.pop("outcomes")), **a)
        chain.append(SignedAnchor(anchor, Claim(**item["claim"])))
    return EvidenceCampaign(c, seal, custodian, keys[data["reviewer_key"]],
                            keys[data["observer_key"]], tuple(chain))


def execute(mode: str, data: dict[str, Any], keys: dict[str, TrustKey],
            journal: Path | None, root: Path | None, now_ms: int) -> object:
    if mode == "memory":
        _scope(data, {"campaigns"})
        if journal is not None or root is not None:
            raise ValueError("memory needs no journal or inputs")
        return memory(tuple(bundle(x, keys) for x in data["campaigns"]), keys, now_ms)
    extra = {"snapshot": set(), "anchor-check": set(), "guarded-step": set(),
             "challenge": {"task"}, "priorities": {"history"},
             "resources": {"history", "resource_policy"}}
    _scope(data, {"bundle"} | extra[mode])
    b = bundle(data["bundle"], keys)
    c, seal, cu, rs, obs = b.campaign, b.seal, b.custodian, b.reviewer, b.observer
    if journal is None:
        raise ValueError("explicit journal required")
    if (root is not None) != (mode in ("guarded-step", "challenge")):
        raise ValueError("task input root required only for execution or replay")

    def anchor(queue: Queue) -> Anchor:
        return snapshot(c, seal, cu, rs, obs, keys, queue, b.chain, now_ms)

    if mode != "snapshot":
        verify_chain(c, seal, cu, rs, obs, keys, b.chain, now_ms)
    if mode == "guarded-step":
        if root is None:
            raise ValueError("input root required")

        def guard(queue: Queue) -> None:
            anchor(queue)
        # Guard is checked inside the reservation transaction.
        return step(journal, c, seal, cu, rs, keys, root, now_ms,
                    lambda: time.time_ns()//1_000_000, guard)
    queue = inspect(journal, c, seal, cu, rs, keys, now_ms)
    current = anchor(queue)
    if mode == "snapshot":
        return current
    if mode == "anchor-check":
        return {"checked_anchor_sha256": stable_hash(b.chain[-1]),
                "current": current, "status": "NO_REGRESSION_AGAINST_SUPPLIED_ANCHOR"}
    if mode == "resources":
        return profile(c, queue, tuple(bundle(x, keys) for x in data["history"]), keys,
                       ResourcePolicy(**data["resource_policy"]), now_ms)
    if mode == "priorities":
        history = memory(tuple(bundle(x, keys) for x in data["history"]), keys, now_ms)
        return prioritize(c, queue, history) if now_ms < c.expires_ms else ()
    if root is None:
        raise ValueError("challenge input root")
    task = next((t for t in c.tasks if t.identity == data["task"]), None)
    outcome = next((o for o in b.chain[-1].anchor.outcomes if o.task == data["task"]), None)
    if task is None or outcome is None or outcome.output_sha256 is None:
        raise ValueError("challenge requires anchored completed evidence")
    try:
        replay = _result_digest(run_task(task, root, keys))
    except Exception:
        replay = None
    return {"task": task.identity, "input_sha256": task.input_sha256,
            "anchor_sha256": stable_hash(b.chain[-1]), "expected": outcome.output_sha256,
            "recomputed": replay, "status": ("REPLAY_FAILED" if replay is None else
                                              "MATCH" if replay == outcome.output_sha256
                                              else "MISMATCH"),
            "authority": "OFFLINE_REPRODUCIBILITY_ONLY", "authorizes_orders": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "anchor-check", "guarded-step",
                                        "challenge", "memory", "priorities", "resources"))
    for option in ("input", "trust", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--trust-sha256", required=True)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--input-root", type=Path)
    args = parser.parse_args()
    data = _read(args.input, args.input_sha256, 64 << 20)
    if data.pop("authority", None) != "RESEARCH_ONLY":
        raise ValueError("research-only scope")
    trust = _read(args.trust, args.trust_sha256, 64 << 10)
    _scope(trust, {"keys"})
    keys: dict[str, TrustKey] = {}
    for row in trust["keys"]:
        key = TrustKey(**row)
        if key.key_id in keys or any(k.public_hex == key.public_hex for k in keys.values()):
            raise ValueError("duplicate trust identity")
        keys[key.key_id] = key
    if not 1 <= len(keys) <= 64:
        raise ValueError("trust registry bound")
    report = execute(args.mode, data, keys, args.journal, args.input_root,
                     time.time_ns()//1_000_000)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(canonical_json(report)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
