"""Exact joint session sign-flip sensitivity for frozen native strategy families.

One-sided max-statistic adjustment under the joint sign-symmetry null.
No claim of validity without independent sessions and joint sign symmetry
under the null; no causal identification or trading recommendation. Missing
cells prevent the entire randomization test rather than dropping bad rows.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_native import NS
from .apex_runner_native import RunnerReport, Session
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Family:
    campaign: str
    plan_sha256: str
    execution_policy_sha256: str
    sessions: tuple[Session, ...]
    baseline: str
    candidates: tuple[str, ...]
    delay_ms: int
    stress_ticks: tuple[int, ...]
    clip_cents: int
    alpha_bps: int

    def __post_init__(self) -> None:
        identifier(self.campaign)
        digest(self.plan_sha256)
        digest(self.execution_policy_sha256)
        identifier(self.baseline)
        if (not 4 <= len(self.sessions) <= 16
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                             strict=False))
                or not self.candidates or self.baseline in self.candidates
                or self.candidates != tuple(sorted(set(self.candidates)))
                or not self.stress_ticks or self.stress_ticks[0] != 0
                or self.stress_ticks != tuple(sorted(set(self.stress_ticks)))
                or len(self.candidates)*len(self.stress_ticks) > 16):
            raise ValueError("bounded frozen family/session roster")
        for c in self.candidates:
            identifier(c)
        for s in self.stress_ticks:
            integer(s, 0, 100)
        integer(self.delay_ms, 0, 120_000)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.alpha_bps, 1, 1000)


@dataclass(frozen=True, slots=True)
class FamilyCell:
    candidate: str
    stress_ticks: int
    eligible_signals: int
    matched_signals: int
    session_sums_cents: tuple[int, ...]
    clipped_mean_lower: Rational
    clipped_mean_upper: Rational
    raw_one_sided_p: Rational | None
    max_stat_adjusted_p: Rational | None
    conditional_threshold_crossed: bool


@dataclass(frozen=True, slots=True)
class InferenceReport:
    family_sha256: str
    runner_sha256: str
    reviewed_evidence_sha256: str
    enumeration_count: int
    cells: tuple[FamilyCell, ...]
    status: str
    report_sha256: str
    authority: str = "CONDITIONAL_STATISTICAL_RESEARCH_ONLY"
    verifies_joint_null_symmetry: bool = False
    verifies_independent_sessions: bool = False
    establishes_out_of_sample_alpha: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def evaluate(plan: Plan, report: RunnerReport, family: Family, seal: Claim,
             custodian: TrustKey, observed: Claim, researcher: TrustKey) -> InferenceReport:
    distinct_keys(custodian, researcher)
    family_hash = stable_hash(family)
    verify(seal, custodian, "apex-session-family-seal", "CUSTODIAN", family_hash)
    verify(observed, researcher, "apex-session-family-observation", "RESEARCHER",
           stable_hash((family_hash, report.report_sha256)))
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    if (seal.signed_ms >= observed.signed_ms
            or observed.signed_ms*NS < family.sessions[-1].end_ns
            or report.plan_sha256 != stable_hash(plan)
            or family.plan_sha256 != report.plan_sha256
            or family.execution_policy_sha256 != report.policy_sha256
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or family.delay_ms not in plan.delays_ms or family.stress_ticks != plan.stress_ticks):
        raise ValueError("sealed result binding")
    ids = [i for session in family.sessions for i in session.signals]
    if (len(ids) != len(set(ids)) or {s.identity for s in plan.signals} != set(ids)
            or any(s.kind != "DIRECTIONAL" for s in plan.signals)):
        raise ValueError("complete directional signal roster required")
    signal_times = {s.identity: s.received_ms*NS for s in plan.signals}
    if any(not session.start_ns <= signal_times[i] < session.end_ns
           for session in family.sessions for i in session.signals):
        raise ValueError("signal receipt outside session")
    lookup = {(r.signal, r.policy, r.delay_ms, r.stress_ticks): r for r in report.paths}
    if (len(lookup) != len(report.paths)
            or {r.policy for r in report.paths} != set(family.candidates+(family.baseline,))):
        raise ValueError("family mismatch or duplicate execution cell")
    # Score per session is sum of clipped per-signal contrasts; therefore
    # the statistic weights signals equally, while the null flips sessions.
    labels = tuple((c, s) for c in family.candidates for s in family.stress_ticks)
    matrix: list[tuple[int, ...]] = []
    counts: list[int] = []
    n = len(ids)
    if n > 2000:
        raise ValueError("signal count bound")
    for candidate, stress in labels:
        scores: list[int] = []
        matched = 0
        for session in family.sessions:
            net = 0
            for identity in session.signals:
                a = lookup.get((identity, candidate, family.delay_ms, stress))
                b = lookup.get((identity, family.baseline, family.delay_ms, stress))
                if a is None or b is None:
                    raise ValueError("missing declared family cell")
                if (a.net_cents is None or b.net_cents is None or a.state != "MODELED"
                        or b.state != "MODELED"):
                    continue
                if (not a.marks or not b.marks or a.symbol != b.symbol
                        or a.marks[0].executed_quantity != b.marks[0].executed_quantity
                        or any(not session.start_ns <= m.ns < session.end_ns
                               for row in (a, b) for m in row.marks)):
                    raise ValueError("paired exposure/session path mismatch")
                net += max(-family.clip_cents, min(family.clip_cents,
                                                  a.net_cents-b.net_cents))
                matched += 1
            scores.append(net)
        matrix.append(tuple(scores))
        counts.append(matched)
    totals = [sum(row) for row in matrix]
    raw_hits, adjusted_hits = [0]*len(matrix), [0]*len(matrix)
    enumeration = 0
    if all(count == n for count in counts):
        # Traverse all sign vectors using a Gray code. A session sign is
        # shared across every family cell, retaining cross-cell dependence.
        current = list(totals)
        previous = 0
        enumeration = 1 << len(family.sessions)
        for i in range(enumeration):
            gray = i ^ (i >> 1)
            if i:
                bit = (gray ^ previous).bit_length()-1
                direction = -2 if gray & (1 << bit) else 2
                for j, row in enumerate(matrix):
                    current[j] += direction*row[bit]
            maximum = max(current)
            for j, threshold in enumerate(totals):
                raw_hits[j] += current[j] >= threshold
                adjusted_hits[j] += maximum >= threshold
            previous = gray
    cells: list[FamilyCell] = []
    for j, (candidate, stress) in enumerate(labels):
        missing = n-counts[j]
        low, high = (Fraction(totals[j]-missing*family.clip_cents, n),
                     Fraction(totals[j]+missing*family.clip_cents, n))
        raw_p = Fraction(raw_hits[j], enumeration) if enumeration else None
        adjusted = Fraction(adjusted_hits[j], enumeration) if enumeration else None
        cells.append(FamilyCell(candidate, stress, n, counts[j], matrix[j],
                                Rational.of(low), Rational.of(high),
                                Rational.of(raw_p) if raw_p is not None else None,
                                Rational.of(adjusted) if adjusted is not None else None,
                                adjusted is not None and adjusted*10000 <= family.alpha_bps
                                and low > 0))
    state = "CONDITIONAL_EXACT_TEST_ONLY" if enumeration else "INCOMPLETE_FAMILY_NO_TEST"
    values = (family_hash, report.report_sha256, stable_hash((seal, observed)), enumeration,
              tuple(cells), state)
    return InferenceReport(*values, stable_hash(("apex-session-inference-v1", values)))
