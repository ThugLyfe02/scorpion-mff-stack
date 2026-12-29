"""Sealed multi-capture, cost-stress and cohort diagnostics; research only."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from fractions import Fraction

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_native import NS
from .apex_native_decision_audit import (
    SCALE,
    CalibrationProtocol,
    Capture,
    Forecast,
    Path,
    Replay,
    _loss_bounds,
    calibrate,
)
from .apex_paper_evidence import Intent
from .apex_paper_lifecycle import Campaign
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ChallengeProtocol:
    calibration_sha256: str
    stress_ticks: tuple[int, ...]
    split_ms: int
    wide_spread_ticks: int

    def __post_init__(self) -> None:
        digest(self.calibration_sha256)
        if (not 2 <= len(self.stress_ticks) <= 8
                or self.stress_ticks != tuple(sorted(set(self.stress_ticks)))):
            raise ValueError("stress family")
        for t in self.stress_ticks:
            integer(t, 0, 1000)
        integer(self.split_ms, 1, 4_102_444_800_000)
        integer(self.wide_spread_ticks, 1, 1000)


@dataclass(frozen=True, slots=True)
class StressCell:
    stress_ticks: int
    primary: Path
    secondary: Path
    status: str


@dataclass(frozen=True, slots=True)
class Row:
    intent: str
    root: str
    side: int
    epoch: str
    spread_regime: str
    component: int
    probability_bps: int | None
    cells: tuple[StressCell, ...]
    robust_label: int | None
    excess_lower: int
    excess_upper: int


@dataclass(frozen=True, slots=True)
class Cohort:
    name: str
    count: int
    known: int
    forecast_count: int
    excess_lower: Rational
    excess_upper: Rational


@dataclass(frozen=True, slots=True)
class Report:
    challenge_sha256: str
    primary_calibration_sha256: str
    secondary_calibration_sha256: str
    rows: tuple[Row, ...]
    cohorts: tuple[Cohort, ...]
    duplicate_records: bool
    shared_export_hashes: tuple[str, ...]
    mismatched_cells: int
    unavailable_cells: int
    unstable_labels: int
    leave_one_component_out_upper: Rational | None
    late_minus_early_lower: Rational | None
    late_minus_early_upper: Rational | None
    findings: tuple[str, ...]
    report_sha256: str
    authority: str = "DESCRIPTIVE_RESEARCH_ONLY"
    proves_capture_independence: bool = False
    establishes_expected_profit: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _spread(replay: Replay, i: Intent, anchor: int, threshold: int) -> str:
    when = anchor*NS
    p = replay.model.native
    books = [b for b in replay.books.get(i.symbol, ())
             if b.segment.start_ns <= when < b.segment.end_ns]
    if len(books) != 1:
        return "UNKNOWN"
    b = books[0]
    k = bisect_left(b.clocks, when)-1
    if k < 0:
        return "UNKNOWN"
    q = b.snapshots[k]
    if (when-q.event_ns > p.max_quote_age_ns or when-b.clocks[k] > p.max_quote_gap_ns
            or q.event_ns >= when):
        return "UNKNOWN"
    return "WIDE" if q.ask-q.bid >= threshold else "NARROW"


def _components(campaign: Campaign, cp: CalibrationProtocol) -> dict[str, int]:
    out: dict[str, int] = {}
    group = 0
    stop = -1
    for i in sorted(campaign.intents, key=lambda i: (i.created_ms, i.identity)):
        start = (i.created_ms+cp.observation_ms)*NS
        end = start+cp.horizon_ms*NS+cp.model.native.max_decision_wait_ns
        if start > stop:
            group += 1
        stop = max(stop, end)
        out[i.identity] = group
    return out


def _cohort(name: str, rows: list[Row]) -> Cohort:
    den = len(rows)*SCALE**2
    return Cohort(name, len(rows), sum(r.robust_label is not None for r in rows),
                  sum(r.probability_bps is not None for r in rows),
                  Rational.of(Fraction(sum(r.excess_lower for r in rows), den)),
                  Rational.of(Fraction(sum(r.excess_upper for r in rows), den)))


def challenge(campaign: Campaign, cp: CalibrationProtocol, calibration_seal: Claim,
              protocol: ChallengeProtocol, challenge_seal: Claim, custodian: TrustKey,
              forecasts: tuple[tuple[Forecast, Claim], ...], forecaster: TrustKey,
              primary: Capture, primary_key: TrustKey, secondary: Capture,
              secondary_key: TrustKey, now_ms: int) -> Report:
    distinct_keys(custodian, forecaster, primary_key, secondary_key)
    if (protocol.calibration_sha256 != stable_hash(cp)
            or challenge_seal.signed_ms >= campaign.starts_ms
            or protocol.stress_ticks[0] != cp.model.stress_ticks
            or not campaign.starts_ms < protocol.split_ms < campaign.expires_ms):
        raise ValueError("challenge protocol scope")
    pin = stable_hash(protocol)
    verify(challenge_seal, custodian, "apex-replication-protocol", "CUSTODIAN", pin)
    a = calibrate(campaign, cp, calibration_seal, custodian, forecasts, forecaster,
                  primary, primary_key, now_ms)
    b = calibrate(campaign, cp, calibration_seal, custodian, forecasts, forecaster,
                  secondary, secondary_key, now_ms)
    ra = Replay(campaign, cp.model, primary, primary_key)
    rb = Replay(campaign, cp.model, secondary, secondary_key)
    groups = _components(campaign, cp)
    indexed_a = {row.path.intent: row for row in a.rows}
    indexed_b = {row.path.intent: row for row in b.rows}
    rows: list[Row] = []
    for i in sorted(campaign.intents, key=lambda i: (i.created_ms, i.identity)):
        anchor = i.created_ms+cp.observation_ms
        end = anchor+cp.horizon_ms
        sa = _spread(ra, i, anchor, protocol.wide_spread_ticks)
        sb = _spread(rb, i, anchor, protocol.wide_spread_ticks)
        regime = sa if sa == sb else "DISAGREEMENT"
        cells: list[StressCell] = []
        labels: set[int] = set()
        unknown = False
        for t in protocol.stress_ticks:
            if t == cp.model.stress_ticks:
                pa, pb = indexed_a[i.identity].path, indexed_b[i.identity].path
            else:
                ra.model = rb.model = replace(cp.model, stress_ticks=t)
                pa, pb = ra.path(i, anchor, end), rb.path(i, anchor, end)
            if pa.net_cents is None or pb.net_cents is None:
                status = "UNAVAILABLE"
                unknown = True
            else:
                # Compare unrounded net and clocks; neither capture is treated
                # as truth. A label may agree despite arithmetic differences.
                status = ("MATCH" if (pa.net_cents, pa.entry_ns, pa.exit_ns) ==
                          (pb.net_cents, pb.entry_ns, pb.exit_ns) else "DISAGREEMENT")
                labels.update((int(pa.net_cents > 0), int(pb.net_cents > 0)))
            cells.append(StressCell(t, pa, pb, status))
        label = next(iter(labels)) if len(labels) == 1 and not unknown else None
        p = indexed_a[i.identity].probability_bps
        _, _, lo, hi = _loss_bounds(p, label, cp.baseline_bps)
        rows.append(Row(i.identity, i.root, i.side,
                        "EARLY" if anchor < protocol.split_ms else "LATE",
                        regime, groups[i.identity], p, tuple(cells), label, lo, hi))
    cohorts: dict[str, list[Row]] = {"ALL": rows}
    components: dict[int, list[Row]] = {}
    for r in rows:
        for name in (f"ROOT:{r.root}", f"SIDE:{r.side}", f"EPOCH:{r.epoch}",
                     f"SPREAD:{r.spread_regime}"):
            cohorts.setdefault(name, []).append(r)
        components.setdefault(r.component, []).append(r)
    summaries = tuple(_cohort(name, obs) for name, obs in sorted(cohorts.items()))
    total = sum(r.excess_upper for r in rows)
    leave = [Fraction(total-sum(r.excess_upper for r in members),
                      (len(rows)-len(members))*SCALE**2)
             for members in components.values() if len(members) < len(rows)]
    common = tuple(sorted({s.original_export_sha256 for s in primary.segments}
                          & {s.original_export_sha256 for s in secondary.segments}))
    early, late = cohorts.get("EPOCH:EARLY"), cohorts.get("EPOCH:LATE")
    drift_lo: Rational | None = None
    drift_hi: Rational | None = None
    if early and late:
        ed, ld = len(early)*SCALE**2, len(late)*SCALE**2
        drift_lo = Rational.of(Fraction(sum(r.excess_lower for r in late), ld)
                               - Fraction(sum(r.excess_upper for r in early), ed))
        drift_hi = Rational.of(Fraction(sum(r.excess_upper for r in late), ld)
                               - Fraction(sum(r.excess_lower for r in early), ed))
    duplicates = stable_hash(primary.records) == stable_hash(secondary.records)
    mismatches = sum(c.status == "DISAGREEMENT" for r in rows for c in r.cells)
    unavailable = sum(c.status == "UNAVAILABLE" for r in rows for c in r.cells)
    unstable = sum(r.robust_label is None for r in rows)
    findings: list[str] = []
    if duplicates or common:
        findings.append("INVESTIGATE_SHARED_CAPTURE_PROVENANCE")
    if mismatches:
        findings.append("RECONCILE_CAPTURE_DISAGREEMENTS")
    if unavailable:
        findings.append("REPAIR_MISSING_CAPTURE_COVERAGE")
    if unstable:
        findings.append("INVESTIGATE_LABEL_SENSITIVITY_OR_MISSINGNESS")
    if a.missing_forecasts:
        findings.append("RECONCILE_MISSING_FORECAST_RECEIPTS")
    if not leave:
        findings.append("COLLECT_NONOVERLAPPING_RESEARCH_WINDOWS")
    if drift_lo is None:
        findings.append("COLLECT_BOTH_PREDECLARED_EPOCHS")
    elif drift_lo.numerator > 0:
        findings.append("INVESTIGATE_LATE_EPOCH_ERROR_INCREASE")
    values = (pin, a.report_sha256, b.report_sha256, tuple(rows), summaries,
              duplicates, common, mismatches, unavailable, unstable,
              Rational.of(max(leave)) if leave else None, drift_lo, drift_hi, tuple(findings))
    return Report(*values, stable_hash(("apex-replication-audit-v1", values)))
