"""Exposure-removal attribution for the existing conservative joint-shock model."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import TICK_CENTS
from .apex_portfolio_guard import (
    AccountLimit,
    AccountState,
    Exposure,
    GuardPolicy,
    GuardReport,
    Shock,
)
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Marginal:
    account: str
    exposure: str
    root: str
    gross_micro: int
    standalone_worst_cents: int
    removal_reduces_worst_cents: int
    losses_at_original_worst: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Attribution:
    guard_sha256: str
    evidence_sha256: str
    rows: tuple[Marginal, ...]
    report_sha256: str
    authority: str = "CONSERVATIVE_SCENARIO_ATTRIBUTION_ONLY"
    establishes_economic_hedge: bool = False
    authorizes_orders: bool = False


def attribute(guard: GuardReport, limits: tuple[AccountLimit, ...],
              states: tuple[AccountState, ...], actual: tuple[Exposure, ...],
              proposed: tuple[Exposure, ...], shocks: tuple[Shock, ...], policy: GuardPolicy,
              claim: Claim, researcher: TrustKey, guard_claim: Claim,
              reviewer: TrustKey) -> Attribution:
    distinct_keys(researcher, reviewer)
    material = (guard.evidence_sha256, guard.evaluated_ms, guard.accounts,
                guard.global_worst_stress_cents, guard.global_gross_micro_equivalent,
                guard.blockers, guard.status)
    pin = stable_hash((guard.report_sha256, limits, states, actual, proposed, shocks, policy))
    verify(guard_claim, reviewer, "apex-marginal-guard", "ACCOUNT_REVIEWER", pin)
    verify(claim, researcher, "apex-marginal-reconstruction", "RESEARCHER", pin)
    if (guard.report_sha256 != stable_hash(("apex-portfolio-guard-v1", material))
            or not guard.evaluated_ms <= guard_claim.signed_ms <= claim.signed_ms
            or not 4 <= len(shocks) <= 32 or len(actual)+len(proposed) > 10000):
        raise ValueError("guard reconstruction binding")
    accounts = {r.account: r for r in guard.accounts}
    exposures = actual+proposed
    if (len(accounts) != len(guard.accounts) or {r.account for r in limits} != set(accounts)
            or {r.account for r in states} != set(accounts)
            or len({p.identity for p in exposures}) != len(exposures)
            or any(p.account not in accounts for p in exposures)):
        raise ValueError("guard account/exposure roster")
    rows: list[Marginal] = []
    for account, summary in sorted(accounts.items()):
        parts = []
        for p in exposures:
            if p.account != account:
                continue
            losses = tuple(p.quantity*TICK_CENTS[p.root]*(
                max(0, -p.side*(s.nq_ticks if p.root in ("NQ", "MNQ") else s.es_ticks))
                + policy.friction_ticks) for s in shocks)
            gross = p.quantity*(1 if p.root.startswith("M") else 10)
            parts.append((p, gross, losses))
        totals = tuple(sum(v[2][j] for v in parts) for j in range(len(shocks)))
        if (totals != summary.scenario_loss_cents or max(totals) != summary.worst_stress_cents
                or sum(v[1] for v in parts) != summary.gross_micro_equivalent):
            raise ValueError("scenario reconstruction disagrees with reviewed guard")
        worst = max(totals)
        for p, gross, loss in parts:
            remaining = max(a-b for a, b in zip(totals, loss, strict=True))
            rows.append(Marginal(account, p.identity, p.root, gross, max(loss), worst-remaining,
                                 tuple(v for v, total in zip(loss, totals, strict=True)
                                       if total == worst)))
    values = (guard.report_sha256, stable_hash((pin, claim, guard_claim)), tuple(rows))
    return Attribution(*values, stable_hash(("apex-marginal-risk-v1", values)))
