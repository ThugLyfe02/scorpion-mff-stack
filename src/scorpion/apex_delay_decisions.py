"""Sealed delay, cost and abstention diagnostics on independently audited paths.

Finite-roster clipped contrasts, not estimates of future returns. Decisions are
prospective only when independently observed; signatures alone do not prove time.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_native import NS
from .apex_path_integrity import Integrity
from .apex_runner_native import RunnerReport, Session
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Decision:
    signal: str
    action: str
    observed_ms: int
    evidence_sha256: str

    def __post_init__(self) -> None:
        identifier(self.signal)
        if self.action not in ("ALLOW", "REJECT", "UNKNOWN"):
            raise ValueError("decision action")
        integer(self.observed_ms, 1, MAX_MS)
        digest(self.evidence_sha256)


@dataclass(frozen=True, slots=True)
class Policy:
    arm: str
    sessions: tuple[Session, ...]
    costs_cents_per_contract: tuple[int, ...]
    clip_cents: int

    def __post_init__(self) -> None:
        identifier(self.arm)
        integer(self.clip_cents, 1, 100_000_000)
        if (not 2 <= len(self.sessions) <= 128
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(s.identity == "ALL" or not s.signals for s in self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))
                or not 1 <= len(self.costs_cents_per_contract) <= 12
                or self.costs_cents_per_contract[0] != 0
                or self.costs_cents_per_contract !=
                tuple(sorted(set(self.costs_cents_per_contract)))):
            raise ValueError("sealed delay family")
        for cost in self.costs_cents_per_contract:
            integer(cost, 0, 100_000)


@dataclass(frozen=True, slots=True)
class Bound:
    count: int
    known: int
    lower: Rational
    upper: Rational


@dataclass(frozen=True, slots=True)
class Cell:
    session: str
    delay_ms: int
    stress_ticks: int
    extra_cost_cents_per_contract: int
    net_vs_flat: Bound
    net_vs_zero_delay: Bound
    selective_vs_allow_all: Bound
    selective_vs_flat: Bound
    rejected_known: int
    rejected_foregone_gain_cents: int
    rejected_avoided_loss_cents: int


@dataclass(frozen=True, slots=True)
class Report:
    family_sha256: str
    runner_sha256: str
    audit_sha256: str
    decisions_sha256: str
    cells: tuple[Cell, ...]
    report_sha256: str
    authority: str = "CLIPPED_RESEARCH_DIAGNOSTICS_ONLY"
    verifies_decision_clock: bool = False
    authorizes_orders: bool = False


def _clip(value: int, cap: int) -> int:
    return min(cap, max(-cap, value))


def _bound(values: list[int | None], cap: int) -> Bound:
    known = [_clip(v, cap) for v in values if v is not None]
    n = len(values)
    missing = n-len(known)
    return Bound(n, len(known), Rational.of(Fraction(sum(known)-missing*cap, n)),
                 Rational.of(Fraction(sum(known)+missing*cap, n)))


def evaluate(plan: Plan, runner: RunnerReport, audit: Integrity, policy: Policy,
             decisions: tuple[Decision, ...], seal: Claim, custodian: TrustKey,
             observation: Claim, observer: TrustKey, evidence: Claim, researcher: TrustKey) -> Report:
    distinct_keys(custodian, observer, researcher)
    family = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
    decision_hash = stable_hash((family, decisions))
    verify(seal, custodian, "apex-delay-seal", "CUSTODIAN", family)
    verify(observation, observer, "apex-delay-decisions", "SOURCE_OBSERVER", decision_hash)
    verify(evidence, researcher, "apex-delay-review", "RESEARCHER",
           stable_hash((family, runner.report_sha256, audit.report_sha256, decision_hash)))
    raw = (runner.plan_sha256, runner.admission_sha256, runner.policy_sha256, runner.paths)
    checked = (audit.runner_sha256, audit.capture_sha256, audit.cells, audit.verified,
               audit.unknown, audit.invalid, audit.status)
    if (runner.plan_sha256 != stable_hash(plan)
            or runner.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or audit.report_sha256 != stable_hash(("apex-path-integrity-v1", checked))
            or audit.runner_sha256 != runner.report_sha256
            or audit.capture_sha256 != runner.admission_sha256 or audit.invalid
            or not seal.signed_ms*NS < policy.sessions[0].start_ns
            or not seal.signed_ms < observation.signed_ms <= evidence.signed_ms
            or evidence.signed_ms*NS < policy.sessions[-1].end_ns
            or 0 not in plan.delays_ms):
        raise ValueError("delay evidence binding")
    signals = {s.identity: s for s in plan.signals}
    sessions = {i: s for s in policy.sessions for i in s.signals}
    dec = {d.signal: d for d in decisions}
    if (set(sessions) != set(signals) or len(sessions) != sum(len(s.signals)
                                                            for s in policy.sessions)
            or set(dec) != set(signals) or len(dec) != len(decisions)
            or any(s.kind != "DIRECTIONAL"
                   or not sessions[i].start_ns <= s.received_ms*NS < sessions[i].end_ns
                   or not seal.signed_ms <= dec[i].observed_ms <= observation.signed_ms
                   or (dec[i].action != "UNKNOWN" and dec[i].observed_ms != s.received_ms)
                   for i, s in signals.items())):
        raise ValueError("full prospective decision roster")
    paths = {(p.signal, p.policy, p.delay_ms, p.stress_ticks): p for p in runner.paths}
    checks = {(c.signal, c.arm, c.delay_ms, c.stress_ticks): c for c in audit.cells}
    required = {(i, policy.arm, d, t) for i in signals for d in plan.delays_ms
                for t in plan.stress_ticks}
    if (not required <= set(paths) or set(paths) != set(checks)
            or len(paths) != len(runner.paths) or len(checks) != len(audit.cells)
            or len(required)*len(policy.costs_cents_per_contract) > 200_000):
        raise ValueError("delay cell coverage")
    pnl: dict[tuple[str, str, int, int], tuple[int, int, str | None]] = {}
    for k in required:
        p = paths[k]
        if checks[k].status == "VERIFIED":
            session = sessions[k[0]]
            if (p.net_cents is None or not p.marks or p.symbol is None
                    or any(not session.start_ns <= m.ns < session.end_ns for m in p.marks)):
                raise ValueError("verified path scope")
            pnl[k] = (p.net_cents, p.marks[0].executed_quantity, p.symbol)
    for i, _, d, t in required:
        a, b = pnl.get((i, policy.arm, d, t)), pnl.get((i, policy.arm, 0, t))
        if a is not None and b is not None and a[1:] != b[1:]:
            raise ValueError("delay exposure mismatch")
    groups = (("ALL", tuple(signals)), *((s.identity, s.signals) for s in policy.sessions))
    cells = []
    for label, ids in groups:
        for delay in plan.delays_ms:
            for stress in plan.stress_ticks:
                for cost in policy.costs_cents_per_contract:
                    nets: list[int | None] = []
                    contrasts: list[int | None] = []
                    selective: list[int | None] = []
                    against_allow: list[int | None] = []
                    rejected = gains = losses = 0
                    for i in ids:
                        a = pnl.get((i, policy.arm, delay, stress))
                        b = pnl.get((i, policy.arm, 0, stress))
                        net = a[0]-cost*a[1] if a is not None else None
                        base = b[0]-cost*b[1] if b is not None else None
                        nets.append(net)
                        contrasts.append(net-base if net is not None and base is not None else None)
                        action = dec[i].action
                        selective.append(0 if action == "REJECT" else net if action == "ALLOW"
                                         else None)
                        against_allow.append(0 if action == "ALLOW" else -net
                                             if action == "REJECT" and net is not None else None)
                        if action == "REJECT" and net is not None:
                            rejected += 1
                            gains += max(0, _clip(net, policy.clip_cents))
                            losses += max(0, _clip(-net, policy.clip_cents))
                    cap = policy.clip_cents
                    cells.append(Cell(label, delay, stress, cost, _bound(nets, cap),
                                      _bound(contrasts, cap), _bound(against_allow, cap),
                                      _bound(selective, cap), rejected, gains, losses))
    values = (family, runner.report_sha256, audit.report_sha256, decision_hash, tuple(cells))
    return Report(*values, stable_hash(("apex-delay-decisions-v1", values)))
