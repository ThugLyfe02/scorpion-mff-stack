"""Cross-asset paper stress review for an APEX research-only candidate.

This evaluates a supplied scenario, not a maximum loss, prediction, margin quote,
order, or recommendation. Never grants futures execution authority.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_futures import TICK_CENTS, Contract
from .options_king_campaign import FuturesResearchCandidate


@dataclass(frozen=True, slots=True)
class JointStressPolicy:
    portfolio_limit_cents: int
    futures_limit_cents: int
    available_margin_cents: int
    max_contracts: int

    def __post_init__(self) -> None:
        if any(type(x) is not int or x <= 0 for x in (
            self.portfolio_limit_cents, self.futures_limit_cents, self.available_margin_cents,
            self.max_contracts,
        )):
            raise ValueError("positive integer stress limits required")


@dataclass(frozen=True, slots=True)
class JointStressReview:
    admitted_for_review: bool
    reason: str
    futures_stress_cents: int
    joint_stress_cents: int
    margin_cents: int
    authority: str = "RESEARCH_ONLY"


def review_joint_stress(
    candidate: FuturesResearchCandidate,
    contract: Contract,
    policy: JointStressPolicy,
    *,
    now_ms: int,
    horizon_ms: int,
    quantity: int,
    adverse_ticks: int,
    margin_per_contract_cents: int,
    existing_options_stress_cents: int,
    existing_futures_stress_cents: int,
    existing_futures_margin_cents: int,
) -> JointStressReview:
    """Aggregate conservative supplied loss scenarios without assumed hedge credit."""
    positives = (now_ms, horizon_ms, quantity, adverse_ticks, margin_per_contract_cents)
    nonnegative = (
        existing_options_stress_cents, existing_futures_stress_cents,
        existing_futures_margin_cents,
    )
    if (
        any(type(x) is not int or x <= 0 for x in positives)
        or any(type(x) is not int or x < 0 for x in nonnegative)
    ):
        raise ValueError("invalid stress inputs")
    future = quantity * (adverse_ticks * TICK_CENTS[contract.root] + 2 * contract.fee_cents)
    joint = future + existing_options_stress_cents + existing_futures_stress_cents
    margin = quantity * margin_per_contract_cents + existing_futures_margin_cents
    reason = "REVIEW_REQUIRED"
    if candidate.authority != "RESEARCH_ONLY" or candidate.direction not in (-1, 1):
        reason = "INVALID_CANDIDATE"
    elif candidate.root != contract.root or contract.root not in {"MNQ", "MES"}:
        reason = "CONTRACT_SCOPE_MISMATCH"
    elif not contract.start_ms <= now_ms < now_ms + horizon_ms < contract.end_ms:
        reason = "CONTRACT_WINDOW_MISMATCH"
    elif quantity > policy.max_contracts:
        reason = "CONTRACT_LIMIT"
    elif future + existing_futures_stress_cents > policy.futures_limit_cents:
        reason = "FUTURES_STRESS_LIMIT"
    elif joint > policy.portfolio_limit_cents:
        reason = "JOINT_STRESS_LIMIT"
    elif margin > policy.available_margin_cents:
        reason = "MARGIN_LIMIT"
    return JointStressReview(reason == "REVIEW_REQUIRED", reason, future, joint, margin)
