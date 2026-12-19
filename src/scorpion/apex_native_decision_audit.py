"""Independent, offline native BBO outcome reconstruction for decision research.

All outcomes are hypothetical. A signed normalized capture is not full market
coverage, actual exchange execution, or authority to place or size an order.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_decision_accountability import Decision, Outcome, Protocol, account
from .apex_futures import TICK_CENTS, identifier, integer
from .apex_native import NS, NativePolicy, NativeRecord, Segment, Snapshot, admit_native
from .apex_paper_evidence import Intent
from .apex_paper_lifecycle import Campaign
from .apex_transfer import Rational
from .provenance import stable_hash

SCALE = 10_000


@dataclass(frozen=True, slots=True)
class Model:
    native: NativePolicy
    stress_ticks: int

    def __post_init__(self) -> None:
        integer(self.stress_ticks, 0, 1000)

    @property
    def pin(self) -> str:
        return stable_hash(("apex-fixed-horizon-bbo-v1", self))


@dataclass(frozen=True, slots=True)
class Capture:
    segments: tuple[Segment, ...]
    records: tuple[NativeRecord, ...]
    claim: Claim


@dataclass(frozen=True, slots=True)
class Path:
    intent: str
    start_ms: int
    end_ms: int
    segment: str | None
    status: str
    entry_ns: int | None = None
    exit_ns: int | None = None
    net_cents: int | None = None
    midpoint_net_twice_cents: int | None = None
    friction_twice_cents: int | None = None
    worst_observed_liquidation_cents: int | None = None


@dataclass(frozen=True, slots=True)
class Book:
    segment: Segment
    snapshots: tuple[Snapshot, ...]
    clocks: tuple[int, ...]


class Replay:
    def __init__(self, campaign: Campaign, model: Model, capture: Capture,
                 reviewer: TrustKey) -> None:
        admitted = admit_native(campaign.contracts, capture.segments, capture.records,
                                capture.claim, reviewer)
        self.pin = admitted.report_sha256
        self.model = model
        self.contracts = {c.symbol: c for c in campaign.contracts}
        self.books: dict[str, list[Book]] = {}
        for a in admitted.audits:
            if a.blockers or not a.snapshots:
                continue
            clocks = tuple(q.recv_ns+model.native.modeled_capture_lag_ns for q in a.snapshots)
            self.books.setdefault(a.segment.symbol, []).append(Book(a.segment, a.snapshots, clocks))
        self.work = 0

    def path(self, intent: Intent, start_ms: int, end_ms: int) -> Path:
        p = self.model.native
        stress = self.model.stress_ticks
        c = self.contracts[intent.symbol]
        start, end = start_ms*NS, end_ms*NS
        base = (intent.identity, start_ms, end_ms)
        limit = end+p.max_decision_wait_ns
        if not c.start_ms*NS <= start < end < limit < c.end_ms*NS:
            return Path(*base, None, "CONTRACT_WINDOW_UNKNOWN")
        eligible = [b for b in self.books.get(c.symbol, ())
                    if b.segment.start_ns <= start
                    and limit < b.segment.end_ns]
        if len(eligible) != 1:
            return Path(*base, None, "CAPTURE_WINDOW_UNKNOWN")
        b = eligible[0]

        def first(when: int, deadline: int) -> int | None:
            for k in range(bisect_right(b.clocks, when), len(b.clocks)):
                self.work += 1
                if self.work > 4_000_000:
                    raise ValueError("native outcome work bound")
                if b.clocks[k] > deadline:
                    break
                if b.snapshots[k].event_ns > when:
                    return k
            return None

        i = first(start, min(end-1, start+p.max_decision_wait_ns))
        j = first(end, limit)
        if i is None or j is None or i >= j:
            return Path(*base, b.segment.identity, "ENDPOINT_UNKNOWN")
        self.work += j-i+1
        if self.work > 4_000_000:
            raise ValueError("native outcome work bound")
        entry, terminal = b.snapshots[i], b.snapshots[j]
        entry_px = entry.price(intent.side, stress)
        qty = intent.quantity
        unit = TICK_CENTS[c.root]*qty
        fees = 2*c.fee_cents*qty
        prev = b.clocks[i]
        worst = 0
        for k in range(i, j+1):
            q, clock = b.snapshots[k], b.clocks[k]
            if (clock-prev > p.max_quote_gap_ns or clock-q.event_ns > p.max_quote_age_ns
                    or min(q.ask_size, q.bid_size) < qty or q.bid <= stress):
                return Path(*base, b.segment.identity, "PATH_UNKNOWN", b.clocks[i], b.clocks[j])
            prev = clock
            mark = intent.side*(q.price(-intent.side, stress)-entry_px)*unit-fees
            worst = min(worst, mark)
        net = intent.side*(terminal.price(-intent.side, stress)-entry_px)*unit-fees
        mid2 = intent.side*(terminal.bid+terminal.ask-entry.bid-entry.ask)*unit
        friction2 = mid2-2*net
        return Path(*base, b.segment.identity, "MODELED", b.clocks[i], b.clocks[j],
                    net, mid2, friction2, worst)


@dataclass(frozen=True, slots=True)
class Match:
    path: Path
    declaration_sha256: str | None
    status: str


@dataclass(frozen=True, slots=True)
class Audit:
    accountability_sha256: str
    admission_sha256: str
    rows: tuple[Match, ...]
    mismatches: int
    missing_declarations: int
    unresolved_paths: int
    report_sha256: str
    authority: str = "OFFLINE_RECONSTRUCTION_ONLY"
    verifies_actual_fills: bool = False
    authorizes_orders: bool = False


def reconstruct(campaign: Campaign, protocol: Protocol, seal: Claim, custodian: TrustKey,
                decisions: tuple[Decision, ...], reviewer: TrustKey,
                outcomes: tuple[tuple[Outcome, Claim], ...], observer: TrustKey,
                model: Model, capture: Capture, capture_key: TrustKey, now_ms: int) -> Audit:
    """Recompute Wave XX outcomes; never accept declarations as market truth."""
    distinct_keys(custodian, reviewer, observer, capture_key)
    declared = account(campaign, protocol, seal, custodian, decisions, reviewer,
                       outcomes, observer, now_ms)
    if protocol.model_sha256 != model.pin or capture.claim.signed_ms > protocol.deadline_ms:
        raise ValueError("reconstruction model or capture chronology")
    replay = Replay(campaign, model, capture, capture_key)
    ds = {d.intent: d for d in decisions}
    os = {o.intent: (o, proof) for o, proof in outcomes}
    rows = []
    for i in sorted(campaign.intents, key=lambda x: (x.created_ms, x.identity)):
        start = ds[i.identity].claim.signed_ms if i.identity in ds else i.expires_ms
        path = replay.path(i, start, start+protocol.horizon_ms)
        pair = os.get(i.identity)
        if pair is None:
            rows.append(Match(path, None, "MISSING_DECLARATION"))
        else:
            o, proof = pair
            if (o.evidence_sha256 != replay.pin or proof.signed_ms < capture.claim.signed_ms):
                status = "EVIDENCE_BINDING_MISMATCH"
            elif o.net_cents != path.net_cents:
                status = "VALUE_MISMATCH"
            elif path.net_cents is None:
                status = "BOTH_UNRESOLVED"
            else:
                status = "MODELED_VALUE_MATCH"
            rows.append(Match(path, stable_hash(o), status))
    values = (declared.report_sha256, replay.pin, tuple(rows),
              sum(r.status in ("VALUE_MISMATCH", "EVIDENCE_BINDING_MISMATCH") for r in rows),
              sum(r.declaration_sha256 is None for r in rows),
              sum(r.path.net_cents is None for r in rows))
    return Audit(*values, stable_hash(("apex-native-decision-audit-v1", values)))


@dataclass(frozen=True, slots=True)
class CalibrationProtocol:
    campaign_sha256: str
    forecaster_sha256: str
    model: Model
    observation_ms: int
    horizon_ms: int
    baseline_bps: int
    deadline_ms: int

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        digest(self.forecaster_sha256)
        integer(self.observation_ms, 1, 60_000)
        integer(self.horizon_ms, 1, 86_400_000)
        integer(self.baseline_bps, 0, SCALE)
        integer(self.deadline_ms, 1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Forecast:
    intent: str
    intent_sha256: str
    probability_bps: int

    def __post_init__(self) -> None:
        identifier(self.intent)
        digest(self.intent_sha256)
        integer(self.probability_bps, 0, SCALE)


@dataclass(frozen=True, slots=True)
class CalibrationRow:
    path: Path
    probability_bps: int | None
    forecast_claim_sha256: str | None
    label: int | None
    loss_lower: int
    loss_upper: int
    excess_lower: int
    excess_upper: int


@dataclass(frozen=True, slots=True)
class Bin:
    low_bps: int
    high_bps: int
    count: int
    known: int
    predicted_mean: Rational
    frequency_lower: Rational
    frequency_upper: Rational


@dataclass(frozen=True, slots=True)
class Calibration:
    protocol_sha256: str
    admission_sha256: str
    rows: tuple[CalibrationRow, ...]
    bins: tuple[Bin, ...]
    missing_forecasts: int
    missing_labels: int
    brier_lower: Rational
    brier_upper: Rational
    excess_brier_lower: Rational
    excess_brier_upper: Rational
    overlap_components: int
    peak_concurrent_windows: int
    report_sha256: str
    authority: str = "DESCRIPTIVE_RESEARCH_ONLY"
    proves_calibrated_probabilities: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _loss_bounds(p: int | None, y: int | None, baseline: int) -> tuple[int, int, int, int]:
    # Extrema over missing labels and missing predictions; squared loss is
    # bounded by 0 and SCALE**2 for any probability in [0, 1].
    losses: list[int] = []
    excess: list[int] = []
    for label in (0, 1) if y is None else (y,):
        truth = label*SCALE
        ref = (baseline-truth)**2
        candidates = (0, SCALE**2) if p is None else ((p-truth)**2,)
        losses.extend(candidates)
        excess.extend(v-ref for v in candidates)
    return min(losses), max(losses), min(excess), max(excess)


def _overlap(windows: list[tuple[int, int]]) -> tuple[int, int]:
    # Connected components of closed planned windows; not effective sample size.
    components = 0
    stop = -1
    edges: list[tuple[int, int]] = []
    for a, b in sorted(windows):
        if a > stop:
            components += 1
        stop = max(stop, b)
        edges.extend(((a, -1), (b, 1)))
    active = peak = 0
    for _, delta in sorted(edges):
        active -= delta
        peak = max(peak, active)
    return components, peak


def calibrate(campaign: Campaign, policy: CalibrationProtocol, seal: Claim, custodian: TrustKey,
              forecasts: tuple[tuple[Forecast, Claim], ...], forecaster: TrustKey,
              capture: Capture, observer: TrustKey, now_ms: int) -> Calibration:
    integer(now_ms, 1, MAX_MS)
    distinct_keys(custodian, forecaster, observer)
    pin = stable_hash(policy)
    latest = (campaign.expires_ms+policy.horizon_ms)*NS+policy.model.native.max_decision_wait_ns
    if (policy.campaign_sha256 != stable_hash(campaign) or seal.signed_ms >= campaign.starts_ms
            or not latest <= policy.deadline_ms*NS <= now_ms*NS
            or capture.claim.signed_ms > policy.deadline_ms):
        raise ValueError("calibration scope or chronology")
    verify(seal, custodian, "apex-calibration-protocol", "CUSTODIAN", pin)
    intents = {i.identity: i for i in campaign.intents}
    if len(forecasts) > len(intents):
        raise ValueError("forecast roster")
    fs = {f.intent: (f, claim) for f, claim in forecasts}
    if len(fs) != len(forecasts) or not fs.keys() <= intents.keys():
        raise ValueError("duplicate or foreign forecasts")
    replay = Replay(campaign, policy.model, capture, observer)
    rows = []
    windows = []
    for i in sorted(campaign.intents, key=lambda x: (x.created_ms, x.identity)):
        start = i.created_ms+policy.observation_ms
        end = start+policy.horizon_ms
        if start >= i.expires_ms:
            raise ValueError("fixed anchor outside intent")
        path = replay.path(i, start, end)
        windows.append((start*NS, end*NS+policy.model.native.max_decision_wait_ns))
        pair = fs.get(i.identity)
        p = None
        claim_hash = None
        if pair:
            f, proof = pair
            if (f.intent_sha256 != stable_hash(i)
                    or not i.created_ms <= proof.signed_ms < start):
                raise ValueError("forecast scope or chronology")
            verify(proof, forecaster, "apex-calibration-forecast", "RESEARCHER",
                   stable_hash((pin, f)))
            p, claim_hash = f.probability_bps, stable_hash(proof)
        y = None if path.net_cents is None else int(path.net_cents > 0)
        rows.append(CalibrationRow(path, p, claim_hash, y, *_loss_bounds(p, y, policy.baseline_bps)))
    bins = []
    for low in range(0, SCALE, 1000):
        high = low+999 if low < 9000 else SCALE
        members = [r for r in rows if r.probability_bps is not None
                   and low <= r.probability_bps <= high]
        if members:
            n = len(members)
            known = [r.label for r in members if r.label is not None]
            bins.append(Bin(low, high, n, len(known),
                            Rational.of(Fraction(sum(r.probability_bps or 0 for r in members),
                                                 n*SCALE)),
                            Rational.of(Fraction(sum(known), n)),
                            Rational.of(Fraction(sum(known)+n-len(known), n))))
    denominator = len(rows)*SCALE**2
    values = (pin, replay.pin, tuple(rows), tuple(bins),
              sum(r.probability_bps is None for r in rows), sum(r.label is None for r in rows),
              Rational.of(Fraction(sum(r.loss_lower for r in rows), denominator)),
              Rational.of(Fraction(sum(r.loss_upper for r in rows), denominator)),
              Rational.of(Fraction(sum(r.excess_lower for r in rows), denominator)),
              Rational.of(Fraction(sum(r.excess_upper for r in rows), denominator)),
              *_overlap(windows))
    return Calibration(*values, stable_hash(("apex-calibration-v1", values)))
