"""Prospective matched screenshot replay, never an execution authority.

The entire cohort is enrolled before outcomes. A signed complete quote sample
is still a provider declaration, not a fill or guarantee of market coverage.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_integrity as integrity
from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

POLICY = "scorpion.screenshot-replay-policy.v1"
OUTCOME = "scorpion.screenshot-replay-outcome.v1"
STATUS = "scorpion.screenshot-replay-status.v1"
NS = 10**9
SCALE = 10**6


def signing_bytes(payload: dict[str, Any]) -> bytes:
    return b"scorpion.screenshot-replay.v1\0"+canonical_json(payload).encode()


def _key(value: Any, length: int) -> bytes:
    if not isinstance(value, str) or len(value) != length*2:
        raise ValueError("replay key length")
    raw = bytes.fromhex(value)
    if raw.hex() != value:
        raise ValueError("noncanonical replay key")
    return raw


def register(policy: dict[str, Any], registry: Registry) -> int:
    _fields(policy, {"schema", "authority", "screenshot_policy_sha256", "frozen_ns",
                     "expires_ns", "replay_key", "wait_ns", "horizon_ns", "sample_ns",
                     "discount_ppm", "fee_microusd_per_contract", "min_cohort"})
    source = registry.screenshot_policy
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY") or (
            source is None or policy["screenshot_policy_sha256"] != stable_hash(source)
            or registry.screenshot_results or registry.screenshot_replay_policy is not None):
        raise ValueError("prospective replay registration required")
    key = _key(policy["replay_key"], 32)
    if stable_hash(source) in integrity.blocked(registry):
        raise ValueError("replay parent quarantined")
    if key in (bytes.fromhex(source[k]) for k in ("source_key", "ocr_key", "quote_key")):
        raise ValueError("independent replay signer required")
    frozen = integer(policy["frozen_ns"], max(source["frozen_ns"], registry.last_clock),
                     source["expires_ns"]-1)
    expiry = integer(policy["expires_ns"], frozen+1, MAX_NS)
    wait = integer(policy["wait_ns"], NS, 300*NS)
    horizon = integer(policy["horizon_ns"], wait+NS, 3600*NS)
    sample = integer(policy["sample_ns"], NS, 30*NS)
    if horizon % sample or wait % sample or horizon//sample > 360 or expiry-frozen <= horizon:
        raise ValueError("replay schedule unsupported")
    integer(policy["discount_ppm"], 1, 250_000)
    integer(policy["fee_microusd_per_contract"], 0, 10*SCALE)
    integer(policy["min_cohort"], 20, 10000)
    return frozen


def evaluate(entry: dict[str, Any], registry: Registry) -> dict[str, Any]:
    _fields(entry, {"schema", "authority", "payload", "signature", "as_of_ns"})
    policy = registry.screenshot_replay_policy
    if policy is None or (entry["schema"], entry["authority"]) != (OUTCOME, "RESEARCH_ONLY"):
        raise ValueError("replay policy missing")
    clock = integer(entry["as_of_ns"], registry.last_clock, policy["expires_ns"])
    payload = entry["payload"]
    _fields(payload, {"policy_sha256", "evidence_sha256", "contract_key", "samples", "known_ns"})
    try:
        Ed25519PublicKey.from_public_bytes(_key(policy["replay_key"], 32)).verify(
            _key(entry["signature"], 64), signing_bytes(payload))
    except InvalidSignature as exc:
        raise ValueError("replay signature refused") from exc
    pin = digest(payload["evidence_sha256"])
    report = registry.screenshot_results.get(pin)
    blocked = integrity.blocked(registry)
    if (payload["policy_sha256"] != stable_hash(policy) or report is None
            or pin in registry.screenshot_replay_results or pin in blocked
            or stable_hash(policy) in blocked):
        raise ValueError("replay identity, duplicate or quarantine")
    candidate = report["candidate"]
    if candidate is None or payload["contract_key"] != candidate["contract_key"]:
        raise ValueError("replay requires exact candidate")
    start = report["as_of_ns"]
    horizon = policy["horizon_ns"]
    interval = policy["sample_ns"]
    known = integer(payload["known_ns"], start+horizon, clock)
    samples = payload["samples"]
    if not isinstance(samples, list) or len(samples) != horizon//interval:
        raise ValueError("incomplete replay schedule")
    ids: set[str] = set()
    for i, sample in enumerate(samples, 1):
        _fields(sample, {"quote_id_sha256", "event_ns", "known_ns", "bid_microusd",
                         "ask_microusd", "bid_size", "ask_size"})
        qid = digest(sample["quote_id_sha256"])
        if qid in ids or qid in registry.screenshot_quotes or qid in blocked:
            raise ValueError("duplicate or quarantined replay quote")
        ids.add(qid)
        # Strictly within its precommitted sampling bucket; never a later tick.
        end = start+i*interval
        event = integer(sample["event_ns"], end-interval+1, end)
        integer(sample["known_ns"], event, min(end, known))
        bid = integer(sample["bid_microusd"], 1, 10**12)
        integer(sample["ask_microusd"], bid, 10**12)
        integer(sample["bid_size"], 0, 10**6)
        integer(sample["ask_size"], 0, 10**6)
    qty = candidate["quantity"]
    price = candidate["limit_microusd"]
    wait_limit = price*(SCALE-policy["discount_ppm"])//SCALE
    exit_bid = samples[-1]["bid_microusd"]
    liquid = samples[-1]["bid_size"] >= qty
    fees = 2*qty*policy["fee_microusd_per_contract"]
    # Wait policy uses the first qualifying *observed* ask, but assumes the
    # worse frozen limit, so no hindsight-optimal entry is selected.
    reached = any(s["ask_microusd"] <= wait_limit and s["ask_size"] >= qty
                  for s in samples[:policy["wait_ns"]//interval])
    now_pnl = (exit_bid-price)*qty*100-fees if liquid else None
    wait_pnl = ((exit_bid-wait_limit)*qty*100-fees if liquid else None) if reached else 0
    output = {"schema": "scorpion.screenshot-replay-result.v1", "authority": "RESEARCH_ONLY",
              "policy_sha256": stable_hash(policy), "evidence_sha256": pin, "as_of_ns": clock,
              "quote_sha256": sorted(ids), "contract_key": candidate["contract_key"],
              "source_ns": report["source_ns"], "quantity": qty, "entry_limit_microusd": price,
              "wait_limit_microusd": wait_limit, "wait_touch_seen": reached,
              "exit_bid_microusd": exit_bid, "exit_depth_sufficient": liquid,
              "immediate_touch_pnl_microusd": now_pnl, "wait_touch_pnl_microusd": wait_pnl,
              "abstain_pnl_microusd": 0, "actual_fill_verified": False,
              "complete_market_coverage_verified": False, "expected_alpha_verified": False,
              "authorizes_orders": False, "authorizes_live_trading": False}
    return {**output, "report_sha256": stable_hash(output)}


def status(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    policy = registry.screenshot_replay_policy
    if policy is None:
        raise ValueError("replay policy missing")
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    blocked = integrity.blocked(registry)
    all_results = registry.screenshot_results
    eligible = {pin for pin, row in all_results.items() if row["candidate"] is not None}
    results = registry.screenshot_replay_results
    usable = [r for pin, r in results.items() if pin not in blocked
              and r["report_sha256"] not in blocked
              and r["immediate_touch_pnl_microusd"] is not None
              and r["wait_touch_pnl_microusd"] is not None]
    # One calendar UTC day is a conservative grouping label, not independence proof.
    groups = len({r["source_ns"]//(86400*NS) for r in usable})
    overdue = sum(1 for pin in eligible-set(results)
                  if clock >= all_results[pin]["as_of_ns"]+policy["horizon_ns"])
    output = {"schema": "scorpion.screenshot-replay-observatory.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head), "as_of_ns": clock,
              "screenshot_count": len(all_results), "candidate_count": len(eligible),
              "abstention_count": len(all_results)-len(eligible),
              "pending_count": len(eligible-set(results)), "overdue_count": overdue,
              "observed_count": len(results),
              "usable_matched_count": len(usable), "unusable_count": len(results)-len(usable),
              "utc_day_groups": groups, "minimum_cohort": policy["min_cohort"],
              "immediate_touch_pnl_microusd": sum(r["immediate_touch_pnl_microusd"] for r in usable),
              "wait_touch_pnl_microusd": sum(r["wait_touch_pnl_microusd"] for r in usable),
              "immediate_loss_count": sum(r["immediate_touch_pnl_microusd"] < 0 for r in usable),
              "wait_loss_count": sum(r["wait_touch_pnl_microusd"] < 0 for r in usable),
              "abstain_pnl_microusd": 0, "sample_floor_met": len(usable) >= policy["min_cohort"],
              "expected_alpha_verified": False, "authorizes_model_promotion": False,
              "authorizes_orders": False, "authorizes_live_trading": False}
    return {**output, "report_sha256": stable_hash(output)}
