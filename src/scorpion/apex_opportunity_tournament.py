"""Presealed historical opportunity competition, not a live recommendation.

Decision-time declarations are separated from later replay. The hindsight
frontier is a bounded model comparator, not attainable profit or actual fills.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_entry_verdict import Qualification
from .apex_futures import TICK_CENTS, identifier, integer
from .apex_native import NS, NativePolicy
from .apex_native_decision_audit import Capture, Model, Replay
from .apex_paper_evidence import Intent
from .apex_paper_lifecycle import Campaign
from .apex_portfolio_guard import Shock
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Window:
    identity: str
    clock_ms: int
    intents: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.identity)
        integer(self.clock_ms, 1, MAX_MS)
        if not 1 <= len(self.intents) <= 6 or self.intents != tuple(sorted(set(self.intents))):
            raise ValueError("window roster")
        for i in self.intents:
            identifier(i)


@dataclass(frozen=True, slots=True)
class Protocol:
    campaign_sha256: str
    forecaster_key: str
    burden_key: str
    qualification_key: str
    capture_key: str
    windows: tuple[Window, ...]
    native: NativePolicy
    delays_ms: tuple[int, ...]
    horizon_ms: int
    stress_ticks: tuple[int, ...]
    extra_fee_cents: tuple[int, ...]
    shocks: tuple[Shock, ...]
    risk_friction_ticks: int
    max_stress_cents: int
    max_gross_micro: int
    hurdle_cents: int
    clip_cents: int
    max_input_age_ms: int
    deadline_ms: int

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        for k in (self.forecaster_key, self.burden_key, self.qualification_key, self.capture_key):
            identifier(k)
        for xs, n, high in ((self.delays_ms, 3, 60_000), (self.stress_ticks, 4, 1000),
                            (self.extra_fee_cents, 3, 100_000)):
            if not 1 <= len(xs) <= n or xs[0] != 0 or xs != tuple(sorted(set(xs))):
                raise ValueError("scenario grid")
            for x in xs:
                integer(x, 0, high)
        integer(self.horizon_ms, 1, 86_400_000)
        integer(self.risk_friction_ticks, 0, 1000)
        integer(self.max_stress_cents, 1, 10**12)
        integer(self.max_gross_micro, 1, 10000)
        integer(self.hurdle_cents, 0, 10**9)
        integer(self.clip_cents, 1, 10**9)
        integer(self.max_input_age_ms, 1, 60_000)
        integer(self.deadline_ms, 1, MAX_MS)
        if (not 1 <= len(self.windows) <= 64
                or len({w.identity for w in self.windows}) != len(self.windows)
                or not 4 <= len(self.shocks) <= 16
                or len({s.name for s in self.shocks}) != len(self.shocks)
                or {(s.nq_ticks > 0, s.es_ticks > 0) for s in self.shocks
                    if s.nq_ticks and s.es_ticks} !=
                {(False, False), (True, True), (False, True), (True, False)}):
            raise ValueError("window/shock roster")
        end = 0
        for w in self.windows:
            if w.clock_ms*NS <= end:
                raise ValueError("overlapping decision windows")
            end = (w.clock_ms+self.delays_ms[-1]+self.horizon_ms)*NS+self.native.max_decision_wait_ns
        if end >= self.deadline_ms*NS:
            raise ValueError("capture deadline")
        if sum((len(self.delays_ms)+1)**len(w.intents) for w in self.windows) > 100_000:
            raise ValueError("enumeration work bound")


@dataclass(frozen=True, slots=True, order=True)
class Alternative:
    intent: str
    delay_ms: int

    def __post_init__(self) -> None:
        identifier(self.intent)
        integer(self.delay_ms, 0, 60_000)


@dataclass(frozen=True, slots=True)
class Estimate:
    alternative: Alternative
    baseline_net_lower_cents: int

    def __post_init__(self) -> None:
        integer(self.baseline_net_lower_cents, -10**12, 10**12)


@dataclass(frozen=True, slots=True)
class Forecast:
    window: str
    estimates: tuple[Estimate, ...]

    def __post_init__(self) -> None:
        identifier(self.window)
        if len(self.estimates) > 18:
            raise ValueError("forecast bound")


@dataclass(frozen=True, slots=True)
class Burden:
    window: str
    gross_micro: int
    shock_loss_cents: tuple[int, ...]

    def __post_init__(self) -> None:
        identifier(self.window)
        integer(self.gross_micro, 0, 10000)
        if not 4 <= len(self.shock_loss_cents) <= 16:
            raise ValueError("burden roster")
        for loss in self.shock_loss_cents:
            integer(loss, 0, 10**12)


@dataclass(frozen=True, slots=True)
class Cell:
    alternative: Alternative
    stress_ticks: int
    extra_fee_cents: int
    replay_status: str
    net_cents: int | None
    midpoint_net_twice_cents: int | None
    friction_twice_cents: int | None


@dataclass(frozen=True, slots=True)
class Scenario:
    stress_ticks: int
    extra_fee_cents: int
    chosen_lower: int
    chosen_upper: int
    oracle_lower: int
    oracle_upper: int
    regret_lower: int
    regret_upper: int


@dataclass(frozen=True, slots=True)
class WindowResult:
    identity: str
    alternatives: tuple[Alternative, ...]
    chosen: tuple[Alternative, ...]
    choice_state: str
    blockers: tuple[str, ...]
    feasible_portfolios: int
    forecast_eligible_portfolios: int
    declared_robust_score_cents: int
    gross_micro: int | None
    worst_joint_stress_cents: int | None
    cells: tuple[Cell, ...]
    scenarios: tuple[Scenario, ...]


@dataclass(frozen=True, slots=True)
class Report:
    protocol_sha256: str
    evidence_sha256: str
    admission_sha256s: tuple[str, ...]
    windows: tuple[WindowResult, ...]
    report_sha256: str
    authority: str = "HISTORICAL_OPPORTUNITY_DIAGNOSTICS_ONLY"
    establishes_expected_profit: bool = False
    verifies_account_authentication: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def _risk(options: tuple[Alternative, ...], intents: dict[str, Intent],
          burden: Burden, p: Protocol) -> tuple[int, int]:
    chosen = [intents[a.intent] for a in options]
    gross = burden.gross_micro+sum(i.quantity*(1 if i.root.startswith("M") else 10)
                                   for i in chosen)
    losses = [base+sum(i.quantity*TICK_CENTS[i.root]*(
        max(0, -i.side*(s.nq_ticks if i.root in ("NQ", "MNQ") else s.es_ticks))
        +p.risk_friction_ticks) for i in chosen)
              for s, base in zip(p.shocks, burden.shock_loss_cents, strict=True)]
    return gross, max(losses)


def _portfolios(window: Window, p: Protocol, intents: dict[str, Intent],
                burden: Burden) -> list[tuple[Alternative, ...]]:
    result: list[tuple[Alternative, ...]] = [()]
    for combo in product(*[(None, *(Alternative(i, d) for d in p.delays_ms))
                           for i in window.intents]):
        options = tuple(a for a in combo if a is not None)
        selected = [intents[a.intent] for a in options]
        # Do not claim simultaneous independent access to the same displayed
        # book, or count repeated versions of one caller signal as diversification.
        if (not options or len({i.symbol for i in selected}) != len(selected)
                or len({i.signal for i in selected}) != len(selected)
                or len({("NQ" if i.root in ("NQ", "MNQ") else "ES")
                        for i in selected}) != len(selected)):
            continue
        gross, loss = _risk(options, intents, burden, p)
        if gross <= p.max_gross_micro and loss <= p.max_stress_cents:
            result.append(options)
    return result


def _score(a: Alternative, estimates: dict[Alternative, int],
           intents: dict[str, Intent], p: Protocol) -> int:
    i = intents[a.intent]
    return estimates[a]-i.quantity*(2*p.stress_ticks[-1]*TICK_CENTS[i.root]
                                    +p.extra_fee_cents[-1])


def _bounds(options: tuple[Alternative, ...], cells: dict[Alternative, Cell],
            clip: int) -> tuple[int, int]:
    low = high = 0
    for a in options:
        if (v := cells[a].net_cents) is None:
            low -= clip
            high += clip
        else:
            clipped = min(clip, max(-clip, v))
            low += clipped
            high += clipped
    return low, high


def evaluate(c: Campaign, p: Protocol, seal: Claim, qualification: Qualification,
             qualification_claim: Claim, forecasts: tuple[tuple[Forecast, Claim], ...],
             burdens: tuple[tuple[Burden, Claim], ...], capture: Capture,
             keys: dict[str, TrustKey], now_ms: int) -> Report:
    integer(now_ms, p.deadline_ms, MAX_MS)
    pin = stable_hash(p)
    cu = keys[seal.key_id]
    qu = keys[qualification_claim.key_id]
    md = keys[capture.claim.key_id]
    fk, bk = keys[p.forecaster_key], keys[p.burden_key]
    distinct_keys(cu, qu, md, fk, bk)
    if (fk.role != "RESEARCHER" or bk.role != "ACCOUNT_REVIEWER"
            or qu.key_id != p.qualification_key or md.key_id != p.capture_key
            or any(proof.key_id != fk.key_id for _, proof in forecasts)
            or any(proof.key_id != bk.key_id for _, proof in burdens)):
        raise ValueError("campaign role scope")
    verify(seal, cu, "apex-opportunity-protocol", "CUSTODIAN", pin)
    verify(qualification_claim, qu, "apex-entry-qualification", "RESEARCHER",
           stable_hash(qualification))
    if (p.campaign_sha256 != stable_hash(c) or p.max_gross_micro > c.max_gross_micro
            or not seal.signed_ms < c.starts_ms
            or not qualification_claim.signed_ms < c.starts_ms
            or qualification.strategy_sha256 != c.strategy_sha256
            or qualification.seal_sha256 != c.seal_sha256
            or not c.expires_ms <= capture.claim.signed_ms <= p.deadline_ms
            or (p.windows[-1].clock_ms+p.delays_ms[-1]+p.horizon_ms)*NS
            +p.native.max_decision_wait_ns >= capture.claim.signed_ms*NS):
        raise ValueError("campaign/qualification/capture binding")
    intents = {i.identity: i for i in c.intents}
    roster = [i for w in p.windows for i in w.intents]
    if len(roster) != len(set(roster)) or set(roster) != set(intents):
        raise ValueError("full intent roster")
    wm = {w.identity: w for w in p.windows}
    for w in p.windows:
        if any(not intents[i].created_ms <= w.clock_ms
               or w.clock_ms+p.delays_ms[-1] >= intents[i].expires_ms for i in w.intents):
            raise ValueError("decision window outside intent")
    fs: dict[str, Forecast] = {}
    bs: dict[str, Burden] = {}
    for forecast, proof in forecasts:
        if forecast.window not in wm or forecast.window in fs:
            raise ValueError("foreign or duplicate forecast")
        w = wm[forecast.window]
        verify(proof, keys[proof.key_id], "apex-opportunity-forecast", "RESEARCHER",
               stable_hash((pin, forecast)))
        allowed = {Alternative(i, d) for i in w.intents for d in p.delays_ms}
        given = {e.alternative for e in forecast.estimates}
        if (len(given) != len(forecast.estimates) or not given <= allowed
                or not max(seal.signed_ms, w.clock_ms-p.max_input_age_ms,
                           max(intents[i].created_ms for i in w.intents))
                <= proof.signed_ms < w.clock_ms):
            raise ValueError("forecast roster/chronology")
        fs[forecast.window] = forecast
    for burden_row, proof in burdens:
        if (burden_row.window not in wm or burden_row.window in bs
                or len(burden_row.shock_loss_cents) != len(p.shocks)):
            raise ValueError("foreign or duplicate burden")
        w = wm[burden_row.window]
        verify(proof, keys[proof.key_id], "apex-opportunity-burden", "ACCOUNT_REVIEWER",
               stable_hash((pin, burden_row)))
        if not max(seal.signed_ms, w.clock_ms-p.max_input_age_ms) <= proof.signed_ms < w.clock_ms:
            raise ValueError("burden chronology")
        bs[burden_row.window] = burden_row
    # Prospective reconstruction: never pass market data into this phase.
    prepared = []
    for w in p.windows:
        alts = tuple(Alternative(i, d) for i in w.intents for d in p.delays_ms)
        b = bs.get(w.identity)
        f = fs.get(w.identity)
        es = {e.alternative: e.baseline_net_lower_cents for e in f.estimates} if f else {}
        blockers = []
        if b is None:
            blockers.append("MISSING_BURDEN")
        elif b.gross_micro > p.max_gross_micro or max(b.shock_loss_cents) > p.max_stress_cents:
            blockers.append("BASELINE_RISK_EXCEEDS_LIMIT")
        if set(es) != set(alts):
            blockers.append("INCOMPLETE_FORECAST_ROSTER")
        if (qualification.status != "PAPER_REVIEW_QUALIFIED"
                or qualification.expires_ms <= w.clock_ms+p.delays_ms[-1]):
            blockers.append("QUALIFICATION_BLOCKED_OR_EXPIRED")
        plans = _portfolios(w, p, intents, b) if b is not None else [()]
        eligible = [a for a in plans if not blockers and all(x in es for x in a)]
        chosen = min((-sum(_score(x, es, intents, p) for x in a), len(a), a)
                     for a in eligible)[2] if eligible else ()
        score = sum(_score(x, es, intents, p) for x in chosen)
        if score <= p.hurdle_cents:
            chosen, score = (), 0
        prepared.append((w, alts, b, tuple(blockers), plans, len(eligible), chosen, score))

    replays = {s: Replay(c, Model(p.native, s), capture, md) for s in p.stress_ticks}
    rows = []
    for w, alts, burden, reasons, plans, eligible_count, chosen, score in prepared:
        cells = []
        scenarios = []
        for s, replay in replays.items():
            paths = {a: replay.path(intents[a.intent], w.clock_ms+a.delay_ms,
                                   w.clock_ms+a.delay_ms+p.horizon_ms) for a in alts}
            for fee in p.extra_fee_cents:
                lookup = {}
                for a, path in paths.items():
                    add = fee*intents[a.intent].quantity
                    cell = Cell(a, s, fee, path.status,
                                None if path.net_cents is None else path.net_cents-add,
                                path.midpoint_net_twice_cents,
                                None if path.friction_twice_cents is None
                                else path.friction_twice_cents+2*add)
                    lookup[a] = cell
                    cells.append(cell)
                lo, hi = _bounds(chosen, lookup, p.clip_cents)
                # An unknown burden cannot establish a risk-feasible hindsight
                # comparator, so omit this scenario entirely.
                if burden is None:
                    continue
                bounds = [_bounds(a, lookup, p.clip_cents) for a in plans]
                oracle_lo, oracle_hi = max(x[0] for x in bounds), max(x[1] for x in bounds)
                differences = []
                selected_set = set(chosen)
                for portfolio in plans:
                    other = set(portfolio)
                    pl, ph = _bounds(tuple(sorted(other-selected_set)), lookup, p.clip_cents)
                    ml, mh = _bounds(tuple(sorted(selected_set-other)), lookup, p.clip_cents)
                    differences.append((pl-mh, ph-ml))
                scenarios.append(Scenario(s, fee, lo, hi, oracle_lo, oracle_hi,
                                          max(x[0] for x in differences),
                                          max(x[1] for x in differences)))
        gross, loss = _risk(chosen, intents, burden, p) if burden else (None, None)
        state = ("BLOCKED" if reasons else "MODELED_SELECTION" if chosen
                 else "ABSTAINED_BELOW_HURDLE_OR_RISK_LIMIT")
        rows.append(WindowResult(w.identity, alts, chosen, state, reasons, len(plans),
                                 eligible_count, score, gross, loss, tuple(cells), tuple(scenarios)))
    evidence = stable_hash((seal, qualification, qualification_claim, forecasts, burdens,
                            capture.claim))
    values = (pin, evidence, tuple(r.pin for r in replays.values()), tuple(rows))
    return Report(*values, stable_hash(("apex-opportunity-tournament-v1", values)))
