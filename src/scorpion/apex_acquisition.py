"""Narrow cost-estimation manifests for dated CME futures research.

No vendor client, HTTP request, paid data acquisition, entitlement assertion
or purchase authorization. Instrument IDs and active windows are supplied
from an independently verified definition/roll source.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .apex_attestation import MAX_MS, digest
from .apex_futures import ROOTS, TICK_CENTS, Plan, identifier, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class InstrumentBinding:
    symbol: str
    instrument_id: int
    start_ms: int
    end_ms: int
    definition_sha256: str

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.instrument_id, 1, 2**32-1)
        integer(self.start_ms, 1, MAX_MS-1)
        integer(self.end_ms, self.start_ms+1, MAX_MS)
        digest(self.definition_sha256)


@dataclass(frozen=True, slots=True)
class AcquisitionPolicy:
    schemas: tuple[str, ...]
    lookback_ms: int
    merge_gap_ms: int
    max_window_ms: int
    max_requests: int
    budget_microusd: int
    max_billable_bytes: int
    quote_max_age_ms: int
    peer_context: bool = False

    def __post_init__(self) -> None:
        if (not self.schemas or self.schemas != tuple(sorted(set(self.schemas)))
                or not set(self.schemas) <= {"mbp-1", "mbo", "trades"}):
            raise ValueError("explicit schemas required")
        integer(self.lookback_ms, 0, 3_600_000)
        integer(self.merge_gap_ms, 0, 600_000)
        integer(self.max_window_ms, 1, 86_400_000)
        integer(self.max_requests, 1, 20_000)
        integer(self.budget_microusd, 0, 1_000_000_000_000)
        integer(self.max_billable_bytes, 0, 10**13)
        integer(self.quote_max_age_ms, 1, 86_400_000)
        if type(self.peer_context) is not bool:
            raise ValueError("peer context flag")


@dataclass(frozen=True, slots=True)
class Request:
    identity: str
    symbol: str
    instrument_id: int
    schema: str
    start_ms: int
    end_ms: int
    signals: tuple[str, ...]
    dataset: str = "GLBX.MDP3"
    stype_in: str = "instrument_id"


@dataclass(frozen=True, slots=True)
class Gap:
    signal: str
    reason: str


@dataclass(frozen=True, slots=True)
class Acquisition:
    plan_sha256: str
    bindings_sha256: str
    policy_sha256: str
    requests: tuple[Request, ...]
    gaps: tuple[Gap, ...]
    unmerged_symbol_ms: int
    merged_symbol_ms: int
    report_sha256: str
    authority: str = "METADATA_ESTIMATION_ONLY"
    authorizes_download: bool = False


def plan_acquisition(plan: Plan, bindings: tuple[InstrumentBinding, ...],
                     policy: AcquisitionPolicy) -> Acquisition:
    registry = {c.symbol: c for c in plan.contracts}
    by_symbol = {b.symbol: b for b in bindings}
    if (len(by_symbol) != len(bindings) or not set(by_symbol) <= set(registry)
            or len(bindings) > 128):
        raise ValueError("instrument binding roster")
    id_windows: dict[int, list[InstrumentBinding]] = defaultdict(list)
    for b in bindings:
        c = registry[b.symbol]
        if not c.start_ms <= b.start_ms < b.end_ms <= c.end_ms:
            raise ValueError("binding outside contract")
        id_windows[b.instrument_id].append(b)
    for binding_windows in id_windows.values():
        ordered = sorted(binding_windows, key=lambda item: item.start_ms)
        if any(a.end_ms > b.start_ms for a, b in zip(ordered, ordered[1:], strict=False)):
            raise ValueError("ambiguous vendor instrument ID")
    spans: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    gaps: list[Gap] = []
    unmerged = 0
    for s in plan.signals:
        if s.kind != "DIRECTIONAL":
            continue
        # Source-to-receipt attribution needs source-time history. The later
        # entry-relative horizon may be longer than fixed-signal frontier.
        start = min(s.event_ms, s.received_ms-policy.lookback_ms)
        end = (s.received_ms+max(plan.delays_ms)+2*plan.max_wait_ms+
               plan.horizon_ms+plan.max_gap_ms+1)
        if start < 1 or end > MAX_MS or end-start > policy.max_window_ms:
            gaps.append(Gap(s.identity, "WINDOW_BOUND"))
            continue
        roots = tuple(TICK_CENTS) if policy.peer_context else ROOTS[s.underlying]
        pair = [c for root in roots for c in plan.contracts
                if c.root == root and c.start_ms <= start and end < c.end_ms]
        if len(pair) != len(roots) or len({c.symbol[len(c.root):] for c in pair}) != 1:
            gaps.append(Gap(s.identity, "DATED_CONTRACT_WINDOW_UNAVAILABLE"))
            continue
        if any(c.symbol not in by_symbol or not by_symbol[c.symbol].start_ms <= start
               or end > by_symbol[c.symbol].end_ms for c in pair):
            gaps.append(Gap(s.identity, "INSTRUMENT_DEFINITION_UNAVAILABLE"))
            continue
        for c in pair:
            spans[c.symbol].append((start, end, s.identity))
            unmerged += end-start
    requests: list[Request] = []
    merged_time = 0
    for symbol, intervals in sorted(spans.items()):
        intervals.sort()
        merged: list[tuple[int, int, tuple[str, ...]]] = []
        for start, end, signal in intervals:
            if merged:
                prior_start, prior_end, ids = merged[-1]
                if (start <= prior_end+policy.merge_gap_ms
                        and max(prior_end, end)-prior_start <= policy.max_window_ms):
                    merged[-1] = (prior_start, max(prior_end, end), (*ids, signal))
                    continue
            merged.append((start, end, (signal,)))
        for start, end, ids in merged:
            merged_time += end-start
            signals = tuple(sorted(set(ids)))
            for schema in policy.schemas:
                payload = (symbol, by_symbol[symbol].instrument_id, schema, start, end, signals)
                requests.append(Request(stable_hash(("apex-metadata-request-v1", payload)), *payload))
                if len(requests) > policy.max_requests:
                    raise ValueError("request count bound; no partial plan")
    material = (stable_hash(plan), stable_hash(bindings), stable_hash(policy),
                tuple(requests), tuple(gaps), unmerged, merged_time)
    return Acquisition(*material, stable_hash(("apex-acquisition-v1", material)))


@dataclass(frozen=True, slots=True)
class Estimate:
    request_id: str
    observed_ms: int
    microusd: int
    billable_bytes: int
    records: int
    provider_response_sha256: str

    def __post_init__(self) -> None:
        digest(self.request_id)
        integer(self.observed_ms, 1, MAX_MS)
        integer(self.microusd, 0, 10**12)
        integer(self.billable_bytes, 0, 10**13)
        integer(self.records, 0, 10**12)
        digest(self.provider_response_sha256)


@dataclass(frozen=True, slots=True)
class BudgetReview:
    acquisition_sha256: str
    estimates_sha256: str
    reviewed_ms: int
    status: str
    expected: int
    estimated: int
    total_microusd: int
    total_bytes: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "ESTIMATE_REVIEW_ONLY"
    confirms_provider_entitlement: bool = False
    authorizes_download: bool = False
    guarantees_final_charge: bool = False


def review_budget(acquisition: Acquisition, policy: AcquisitionPolicy,
                  estimates: tuple[Estimate, ...], now_ms: int) -> BudgetReview:
    integer(now_ms, 1, MAX_MS)
    material = (acquisition.plan_sha256, acquisition.bindings_sha256, acquisition.policy_sha256,
                acquisition.requests, acquisition.gaps, acquisition.unmerged_symbol_ms,
                acquisition.merged_symbol_ms)
    if (acquisition.policy_sha256 != stable_hash(policy)
            or acquisition.report_sha256 != stable_hash(("apex-acquisition-v1", material))):
        raise ValueError("acquisition policy or digest")
    expected = {r.identity for r in acquisition.requests}
    if len(expected) != len(acquisition.requests) or any(
        r.identity != stable_hash(("apex-metadata-request-v1",
                                  (r.symbol, r.instrument_id, r.schema, r.start_ms,
                                   r.end_ms, r.signals)))
        or r.dataset != "GLBX.MDP3" or r.stype_in != "instrument_id"
        or r.schema not in policy.schemas or not 1 <= r.start_ms < r.end_ms <= MAX_MS
        or r.end_ms-r.start_ms > policy.max_window_ms for r in acquisition.requests
    ):
        raise ValueError("request identity or scope")
    observed = {e.request_id for e in estimates}
    if len(observed) != len(estimates) or not observed <= expected:
        raise ValueError("duplicate or unknown estimate")
    blockers: set[str] = set()
    if not expected:
        blockers.add("NO_REQUESTS")
    if acquisition.gaps:
        blockers.add("UNRESOLVED_SIGNAL_WINDOWS")
    if observed != expected:
        blockers.add("MISSING_ESTIMATES")
    if any(not 0 <= now_ms-e.observed_ms <= policy.quote_max_age_ms for e in estimates):
        blockers.add("STALE_OR_FUTURE_ESTIMATE")
    cost = sum(e.microusd for e in estimates)
    size = sum(e.billable_bytes for e in estimates)
    if cost > policy.budget_microusd:
        blockers.add("COST_CAP")
    if size > policy.max_billable_bytes:
        blockers.add("BYTE_CAP")
    status = "BLOCKED" if blockers else "ESTIMATES_WITHIN_DECLARED_CAPS"
    result = (acquisition.report_sha256, stable_hash(estimates), now_ms, status,
              len(expected), len(observed), cost, size, tuple(sorted(blockers)))
    return BudgetReview(*result, stable_hash(("apex-budget-v1", result)))
