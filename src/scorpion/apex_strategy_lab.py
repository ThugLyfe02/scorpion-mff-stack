"""Session-stratified policy regret, genealogy and one frozen chronological split.

No fit or inference on holdout. Candidate policies are predeclared. The
split is supplied, not proven to have been sealed before outcomes existed.
All monetary values ending in 2 are twice US cents.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import combinations

from .apex_echo import _validate
from .apex_evidence_envelope import ExactMean
from .apex_frontier import FrontierPolicy, FrontierReport, analyze_frontier
from .apex_futures import ROOTS, Plan, Quote, Report, Signal, identifier, integer
from .apex_titan import TitanPolicy, analyze_titan
from .provenance import stable_hash

_MAX = 4_102_444_800_000


@dataclass(frozen=True, slots=True)
class SessionWindow:
    session: str
    regime: str
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        identifier(self.session)
        identifier(self.regime)
        if self.regime == "UNMAPPED" or self.session == "UNMAPPED":
            raise ValueError("reserved label")
        integer(self.start_ms, 1, _MAX-1)
        integer(self.end_ms, self.start_ms+1, _MAX)


@dataclass(frozen=True, slots=True)
class Candidate:
    name: str
    size: str
    arm: str
    delay_ms: int

    def __post_init__(self) -> None:
        identifier(self.name)
        if self.name == "BASE" or self.size not in ("MINI", "MICRO") or self.arm not in (
            "IMMEDIATE", "DISPLACEMENT_GATE", "RETRACE"
        ):
            raise ValueError("candidate scope")
        integer(self.delay_ms, 0, 120_000)


@dataclass(frozen=True, slots=True)
class LabPolicy:
    split_ms: int
    embargo_ms: int
    clip_cents: int
    minimum_train_sessions: int
    minimum_train_matched: int
    loss_cents: int
    trailing_marked: bool
    max_concurrent: int

    def __post_init__(self) -> None:
        integer(self.split_ms, 1, _MAX)
        integer(self.embargo_ms, 0, 86_400_000)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_train_sessions, 2, 366)
        integer(self.minimum_train_matched, 2, 2000)
        integer(self.loss_cents, 1, 100_000_000)
        integer(self.max_concurrent, 1, 2000)
        if type(self.trailing_marked) is not bool:
            raise ValueError("trailing flag")


@dataclass(frozen=True, slots=True)
class Membership:
    signal: str
    family: str
    partition: str
    session: str
    regime: str


@dataclass(frozen=True, slots=True)
class Observation:
    signal: str
    family: str
    partition: str
    session: str
    regime: str
    candidate: str
    stress_ticks: int
    net2: int | None
    base2: int | None


@dataclass(frozen=True, slots=True)
class Score:
    candidate: str
    stress_ticks: int
    eligible: int
    matched: int
    matched_sessions: int
    candidate_sum2: int | None
    baseline_sum2: int | None
    lower: ExactMean | None
    upper: ExactMean | None
    worst_leave_session_lower: ExactMean | None


@dataclass(frozen=True, slots=True)
class Selection:
    selected: str | None
    reason: str
    train_scores: tuple[Score, ...]


@dataclass(frozen=True, slots=True)
class RegimeScore:
    partition: str
    family: str
    regime: str
    score: Score


@dataclass(frozen=True, slots=True)
class Regret:
    signal: str
    partition: str
    family: str
    stress_ticks: int
    selected_or_base: str
    observed_best: str | None
    hindsight_gap2: int | None


@dataclass(frozen=True, slots=True)
class Genealogy:
    partition: str
    family: str
    stress_ticks: int
    left: str
    right: str
    eligible: int
    common: int
    same_pnl_sign: int
    same_delta_sign: int
    covariance_numerator: int | None
    variance_left_numerator: int | None
    variance_right_numerator: int | None


@dataclass(frozen=True, slots=True)
class ExitContrast:
    partition: str
    root: str
    policy: str
    regime: str
    stress_ticks: int
    score: Score


@dataclass(frozen=True, slots=True)
class CapitalCheck:
    candidate: str
    stress_ticks: int
    status: str
    first_breach_ms: int | None
    max_active: int
    modeled_positions: int
    worst_drawdown2: int | None
    closed2: int | None
    titan_sha256: str


@dataclass(frozen=True, slots=True)
class LabReport:
    frontier_sha256: str
    exit_report_sha256: str
    configuration_sha256: str
    memberships: tuple[Membership, ...]
    observations: tuple[Observation, ...]
    selection: Selection
    holdout_scores: tuple[Score, ...]
    regime_scores: tuple[RegimeScore, ...]
    regret: tuple[Regret, ...]
    genealogy: tuple[Genealogy, ...]
    exit_contrasts: tuple[ExitContrast, ...]
    training_capital: tuple[CapitalCheck, ...]
    capital: tuple[CapitalCheck, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    proves_preregistration: bool = False
    statistical_inference: bool = False
    verifies_account_rules: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def _score(name: str, stress: int, rows: list[Observation], cap: int) -> Score:
    sessions: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    matched = pnl = base = clipped = 0
    for r in rows:
        group = sessions[r.session]
        group[0] += 1
        if r.net2 is None or r.base2 is None:
            continue
        matched += 1
        pnl += r.net2
        base += r.base2
        value = max(-cap, min(cap, r.net2-r.base2))
        clipped += value
        group[1] += 1
        group[2] += value
    n = len(rows)
    unknown = n-matched
    lower = ExactMean(clipped-unknown*cap, n) if n else None
    upper = ExactMean(clipped+unknown*cap, n) if n else None
    deletions = [ExactMean(clipped-v[2]-(unknown-v[0]+v[1])*cap, n-v[0])
                 for v in sessions.values() if n > v[0]]
    worst = min(deletions, key=lambda v: Fraction(v.numerator2, v.denominator), default=None)
    return Score(name, stress, n, matched,
                 sum(v[1] > 0 and k != "UNMAPPED" for k, v in sessions.items()),
                 pnl if matched else None, base if matched else None, lower, upper, worst)


def _selection(train: tuple[Observation, ...], candidates: tuple[Candidate, ...],
               stresses: tuple[int, ...], p: LabPolicy,
               training_capital: tuple[CapitalCheck, ...]) -> Selection:
    """No holdout observations are accepted at this interface."""
    if any(r.partition != "TRAIN" for r in train):
        raise ValueError("selection input contains nontraining rows")
    scores = tuple(_score(c.name, stress,
                          [r for r in train if r.candidate == c.name and r.stress_ticks == stress],
                          2*p.clip_cents) for c in candidates for stress in stresses)
    qualified: list[tuple[Fraction, str]] = []
    for c in candidates:
        checks = [v for v in training_capital if v.candidate == c.name]
        if (len(checks) != len(stresses)
                or any(v.status not in ("NO_OBSERVED_BREACH", "NO_MODELED_POSITIONS")
                       for v in checks)):
            continue
        cells = [v for v in scores if v.candidate == c.name]
        bounds: list[Fraction] = []
        for v in cells:
            if (v.matched < p.minimum_train_matched or v.matched_sessions < p.minimum_train_sessions
                    or v.lower is None or v.worst_leave_session_lower is None
                    or v.lower.numerator2 <= 0 or v.worst_leave_session_lower.numerator2 <= 0):
                break
            bounds.append(min(Fraction(v.lower.numerator2, v.lower.denominator),
                              Fraction(v.worst_leave_session_lower.numerator2,
                                       v.worst_leave_session_lower.denominator)))
        if len(bounds) == len(stresses):
            qualified.append((min(bounds), c.name))
    if not qualified:
        return Selection(None, "NO_POSITIVE_CAPITAL_ADMISSIBLE_TRAIN_CANDIDATE", scores)
    # Deterministic tie-break, no holdout inspection.
    chosen = sorted(qualified, key=lambda x: (-x[0], x[1]))[0][1]
    return Selection(chosen, "TRAIN_ONLY_CAPITAL_GATED_MAX_WORST_CLIPPED_CONTRAST", scores)


def _membership(s: Signal, plan: Plan, windows: tuple[SessionWindow, ...],
                p: LabPolicy) -> Membership:
    # Conservative envelope covers both the fixed-signal and entry-relative labs.
    end = (s.received_ms + max(plan.delays_ms) + 2*plan.max_wait_ms
           + plan.horizon_ms + plan.max_gap_ms)
    partition = ("TRAIN" if end < p.split_ms-p.embargo_ms else
                 "HOLDOUT" if s.event_ms > p.split_ms+p.embargo_ms else "PURGED")
    w = next((w for w in windows if w.start_ms <= s.event_ms and end < w.end_ms), None)
    return Membership(s.identity, s.underlying, partition, w.session if w else "UNMAPPED",
                      w.regime if w else "UNMAPPED")


def _genealogy(rows: list[Observation], left: str, right: str, partition: str,
               family: str, stress: int) -> Genealogy:
    a = {r.signal: r for r in rows if r.candidate == left}
    b = {r.signal: r for r in rows if r.candidate == right}
    if set(a) != set(b):
        raise ValueError("genealogy mismatched roster")
    pairs: list[tuple[int, int, int]] = []
    for signal, x in a.items():
        y = b[signal]
        if x.net2 is not None and y.net2 is not None and x.base2 is not None:
            pairs.append((x.net2, y.net2, x.base2))
    n = len(pairs)
    def sign(v: int) -> int:
        return (v > 0)-(v < 0)
    sx, sy = sum(x for x, _, _ in pairs), sum(y for _, y, _ in pairs)
    return Genealogy(partition, family, stress, left, right, len(a), n,
                     sum(sign(x) == sign(y) for x, y, _ in pairs),
                     sum(sign(x-base) == sign(y-base) for x, y, base in pairs),
                     n*sum(x*y for x, y, _ in pairs)-sx*sy if n >= 2 else None,
                     n*sum(x*x for x, _, _ in pairs)-sx*sx if n >= 2 else None,
                     n*sum(y*y for _, y, _ in pairs)-sy*sy if n >= 2 else None)


def analyze_lab(plan: Plan, tape: tuple[Quote, ...], frontier: FrontierReport,
                fp: FrontierPolicy, exit_report: Report, windows: tuple[SessionWindow, ...],
                candidates: tuple[Candidate, ...], policy: LabPolicy) -> LabReport:
    if (not 1 <= len(candidates) <= 8 or len(windows) > 2000
            or (len(candidates)+3)*len(plan.stress_ticks) > 40
            or len({c.name for c in candidates}) != len(candidates)
            or len({(c.size, c.arm, c.delay_ms) for c in candidates}) != len(candidates)
            or any(c.delay_ms not in plan.delays_ms for c in candidates)
            or any(c.size == "MINI" and c.arm == "IMMEDIATE" and c.delay_ms == 0
                   for c in candidates)):
        raise ValueError("candidate roster")
    if (tuple(sorted(windows, key=lambda w: w.start_ms)) != windows
            or any(a.end_ms > b.start_ms for a, b in zip(windows, windows[1:], strict=False))):
        raise ValueError("session window overlap or ordering")
    # A session ID cannot be recycled for disconnected chronological sessions.
    seen: set[str] = set()
    last = None
    for w in windows:
        if w.session != last:
            if w.session in seen:
                raise ValueError("reused noncontiguous session")
            seen.add(w.session)
        last = w.session
    lookup = _validate(plan, frontier)
    if (frontier.tape_sha256 != stable_hash(tape) or frontier.policy_sha256 != stable_hash(fp)
            or exit_report.plan_sha256 != stable_hash(plan)
            or exit_report.tape_sha256 != frontier.tape_sha256
            or exit_report.report_sha256 != stable_hash(("apex-futures-v1",
                (exit_report.plan_sha256, exit_report.tape_sha256,
                 exit_report.outcomes, exit_report.comparisons)))):
        raise ValueError("lab evidence mismatch")
    memberships = tuple(_membership(s, plan, windows, policy) for s in plan.signals
                        if s.kind == "DIRECTIONAL")
    train_sessions = {m.session for m in memberships if m.partition == "TRAIN"}
    holdout_sessions = {m.session for m in memberships if m.partition == "HOLDOUT"}
    shared = (train_sessions & holdout_sessions)-{"UNMAPPED"}
    memberships = tuple(replace(m, partition="PURGED") if m.session in shared else m
                        for m in memberships)
    by_id = {m.signal: m for m in memberships}
    obs: list[Observation] = []
    names = ("BASE", *(c.name for c in candidates))
    for m in memberships:
        for stress in plan.stress_ticks:
            mini, micro = ROOTS[m.family]
            base = lookup[(m.signal, mini, 0, stress, "IMMEDIATE")].net2
            if m.regime == "UNMAPPED" or m.partition == "PURGED":
                base = None
            obs.append(Observation(m.signal, m.family, m.partition, m.session, m.regime,
                                   "BASE", stress, base, base))
            for c in candidates:
                root = mini if c.size == "MINI" else micro
                value = lookup[(m.signal, root, c.delay_ms, stress, c.arm)].net2
                if m.regime == "UNMAPPED" or m.partition == "PURGED":
                    value = None
                obs.append(Observation(m.signal, m.family, m.partition, m.session, m.regime,
                                       c.name, stress, value, base))
    def capital_for(partition: str, specs: list[tuple[str, str, str, int]]) -> tuple[
        CapitalCheck, ...
    ]:
        ids = {m.signal for m in memberships if m.partition == partition}
        if not ids or any(m.regime == "UNMAPPED" for m in memberships if m.signal in ids):
            return ()
        sub = replace(plan, signals=tuple(s for s in plan.signals if s.identity in ids))
        sub_frontier = analyze_frontier(sub, tape, fp)
        checks: list[CapitalCheck] = []
        mark_work = 0
        for name, size, arm, delay in specs:
            for stress in plan.stress_ticks:
                t = analyze_titan(sub, tape, sub_frontier,
                                 TitanPolicy(size, arm, delay, stress, policy.loss_cents,
                                             policy.trailing_marked, policy.max_concurrent))
                mark_work += len(t.marks)
                if mark_work > 1_000_000:
                    raise ValueError("lab capital mark bound")
                checks.append(CapitalCheck(name, stress, t.status, t.first_breach_ms,
                                           t.max_active, t.modeled_positions, t.worst_drawdown2,
                                           t.final_closed2, t.report_sha256))
        return tuple(checks)

    base_spec = ("BASE", "MINI", "IMMEDIATE", 0)
    training_capital = capital_for("TRAIN", [base_spec, *((c.name, c.size, c.arm, c.delay_ms)
                                                          for c in candidates)])
    selection = _selection(tuple(r for r in obs if r.partition == "TRAIN"),
                           candidates, plan.stress_ticks, policy, training_capital)
    selected = selection.selected or "BASE"
    cap = 2*policy.clip_cents
    holdout = tuple(_score(selected, stress,
                           [r for r in obs if r.partition == "HOLDOUT"
                            and r.candidate == selected and r.stress_ticks == stress], cap)
                    for stress in plan.stress_ticks)
    grouped: dict[tuple[str, str, str, str, int], list[Observation]] = defaultdict(list)
    cells: dict[tuple[str, str, int], list[Observation]] = defaultdict(list)
    per_signal: dict[tuple[str, int], dict[str, Observation]] = defaultdict(dict)
    for r in obs:
        grouped[(r.partition, r.family, r.regime, r.candidate, r.stress_ticks)].append(r)
        cells[(r.partition, r.family, r.stress_ticks)].append(r)
        per_signal[(r.signal, r.stress_ticks)][r.candidate] = r
    regimes = tuple(RegimeScore(part, family, regime, _score(name, stress, values, cap))
                    for (part, family, regime, name, stress), values in sorted(grouped.items()))
    genealogy = tuple(_genealogy(values, a, b, part, family, stress)
                      for (part, family, stress), values in sorted(cells.items())
                      for a, b in combinations(names, 2))
    regrets: list[Regret] = []
    for (signal, stress), values in sorted(per_signal.items()):
        m = by_id[signal]
        known = [(r.net2, name) for name, r in values.items() if r.net2 is not None]
        best: str | None = None
        gap: int | None = None
        if len(known) == len(names):
            best2, best = sorted(known, key=lambda x: (-x[0], x[1]))[0]
            chosen2 = values[selected].net2
            assert chosen2 is not None
            gap = best2-chosen2
        else:
            best, gap = None, None
        regrets.append(Regret(signal, m.partition, m.family, stress, selected, best, gap))
    # Exit policies use their own common entry-relative horizon, never compare
    # those returns directly to the fixed-signal horizon above.
    exit_rows = {(r.signal, r.root, r.policy, r.delay_ms, r.stress_ticks): r
                 for r in exit_report.outcomes}
    expected = {(s.identity, root, arm, delay, stress) for s in plan.signals
                for root in ROOTS[s.underlying] for arm in ("HOLD", "SPLIT", "TRAIL", "SPLIT_TRAIL")
                for delay in plan.delays_ms for stress in plan.stress_ticks}
    if set(exit_rows) != expected or len(exit_rows) != len(exit_report.outcomes):
        raise ValueError("exit report roster")
    exit_groups: dict[tuple[str, str, str, str, int], list[Observation]] = defaultdict(list)
    for outcome in exit_report.outcomes:
        if outcome.signal not in by_id or outcome.delay_ms != 0 or outcome.policy == "HOLD":
            continue
        if not outcome.root.startswith("M") and outcome.policy.startswith("SPLIT"):
            continue
        m = by_id[outcome.signal]
        b = exit_rows[(outcome.signal, outcome.root, "HOLD", 0, outcome.stress_ticks)]
        net2 = 2*outcome.net_cents if outcome.net_cents is not None else None
        base2 = 2*b.net_cents if b.net_cents is not None else None
        if m.regime == "UNMAPPED" or m.partition == "PURGED":
            net2 = base2 = None
        key = (m.partition, outcome.root, outcome.policy, m.regime, outcome.stress_ticks)
        exit_groups[key].append(
            Observation(outcome.signal, m.family, m.partition, m.session, m.regime,
                        outcome.policy, outcome.stress_ticks, net2, base2))
    exits = tuple(ExitContrast(part, root, arm, regime, stress, _score(arm, stress, vals, cap))
                  for (part, root, arm, regime, stress), vals in sorted(exit_groups.items()))
    # Evaluate only the train-selected candidate and baseline on holdout.
    chosen = next((c for c in candidates if c.name == selected), None)
    specs = [base_spec]
    if chosen is not None:
        specs.append((chosen.name, chosen.size, chosen.arm, chosen.delay_ms))
    capital = capital_for("HOLDOUT", specs)
    material = (frontier.report_sha256, exit_report.report_sha256,
                stable_hash((windows, candidates, policy)), memberships, tuple(obs),
                selection, holdout, regimes, tuple(regrets), genealogy, exits,
                training_capital, capital)
    return LabReport(*material, stable_hash(("apex-strategy-lab-v1", material)))
