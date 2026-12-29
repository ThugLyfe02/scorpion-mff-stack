"""Read-only multi-account futures risk dossier for independent human review.

No order routing, brokerage authority, live activation, netting credit across
accounts or claim that shocks bound actual losses. All amounts integer cents;
positions and working orders must be supplied by a separately signed observer.
"""
from __future__ import annotations

from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import TICK_CENTS, Contract, identifier, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class AccountLimit:
    account: str
    provider: str
    environment: str
    rules_sha256: str
    valid_from_ms: int
    expires_ms: int
    max_micro_equivalent: int
    max_stress_cents: int
    minimum_buffer_cents: int

    def __post_init__(self) -> None:
        identifier(self.account)
        identifier(self.provider)
        if self.environment not in ("PAPER", "LIVE"):
            raise ValueError("environment")
        digest(self.rules_sha256)
        integer(self.valid_from_ms, 1, MAX_MS-1)
        integer(self.expires_ms, self.valid_from_ms+1, MAX_MS)
        integer(self.max_micro_equivalent, 1, 10_000)
        integer(self.max_stress_cents, 1, 10**12)
        integer(self.minimum_buffer_cents, 0, 10**12)


@dataclass(frozen=True, slots=True)
class Exposure:
    identity: str
    account: str
    symbol: str
    root: str
    side: int
    quantity: int
    state: str

    def __post_init__(self) -> None:
        identifier(self.identity)
        identifier(self.account)
        Contract(self.root, self.symbol, 1, 2, 1)
        if type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("direction")
        integer(self.quantity, 1, 1000)
        if self.state not in ("POSITION", "WORKING", "PROPOSED"):
            raise ValueError("exposure state")


@dataclass(frozen=True, slots=True)
class AccountState:
    account: str
    observed_ms: int
    buffer_cents: int
    position_count: int
    working_count: int
    export_sha256: str
    reconciled: bool

    def __post_init__(self) -> None:
        identifier(self.account)
        integer(self.observed_ms, 1, MAX_MS)
        integer(self.buffer_cents, -10**12, 10**12)
        integer(self.position_count, 0, 10000)
        integer(self.working_count, 0, 10000)
        digest(self.export_sha256)
        if type(self.reconciled) is not bool:
            raise ValueError("reconciliation flag")


@dataclass(frozen=True, slots=True)
class Shock:
    name: str
    nq_ticks: int
    es_ticks: int

    def __post_init__(self) -> None:
        identifier(self.name)
        integer(self.nq_ticks, -100000, 100000)
        integer(self.es_ticks, -100000, 100000)
        if not self.nq_ticks and not self.es_ticks:
            raise ValueError("zero shock")


@dataclass(frozen=True, slots=True)
class GuardPolicy:
    max_age_ms: int
    max_snapshot_skew_ms: int
    max_global_micro_equivalent: int
    max_index_micro_equivalent: int
    max_global_stress_cents: int
    friction_ticks: int

    def __post_init__(self) -> None:
        integer(self.max_age_ms, 1, 60_000)
        integer(self.max_snapshot_skew_ms, 0, self.max_age_ms)
        integer(self.max_global_micro_equivalent, 1, 100000)
        integer(self.max_index_micro_equivalent, 1, 100000)
        integer(self.max_global_stress_cents, 1, 10**14)
        integer(self.friction_ticks, 0, 1000)


@dataclass(frozen=True, slots=True)
class AccountRisk:
    account: str
    gross_micro_equivalent: int
    nq_micro_equivalent: int
    es_micro_equivalent: int
    scenario_loss_cents: tuple[int, ...]
    worst_stress_cents: int
    remaining_buffer_cents: int
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuardReport:
    evidence_sha256: str
    evaluated_ms: int
    accounts: tuple[AccountRisk, ...]
    global_worst_stress_cents: int
    global_gross_micro_equivalent: int
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "HUMAN_RISK_REVIEW_ONLY"
    establishes_real_broker_state: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def assess(limits: tuple[AccountLimit, ...], states: tuple[AccountState, ...],
           actual: tuple[Exposure, ...], proposed: tuple[Exposure, ...],
           contracts: tuple[Contract, ...], shocks: tuple[Shock, ...], policy: GuardPolicy,
           rule_claim: Claim, reviewer: TrustKey, state_claim: Claim, observer: TrustKey,
           proposal_claim: Claim, researcher: TrustKey, now_ms: int) -> GuardReport:
    distinct_keys(reviewer, observer, researcher)
    integer(now_ms, 1, MAX_MS)
    if (not 1 <= len(limits) <= 100 or len(states) != len(limits)
            or len(actual)+len(proposed) > 10000 or not 4 <= len(shocks) <= 32
            or len({s.name for s in shocks}) != len(shocks)
            or not any(s.nq_ticks < 0 and s.es_ticks < 0 for s in shocks)
            or not any(s.nq_ticks > 0 and s.es_ticks > 0 for s in shocks)
            or not any(s.nq_ticks > 0 > s.es_ticks for s in shocks)
            or not any(s.nq_ticks < 0 < s.es_ticks for s in shocks)):
        raise ValueError("portfolio bounds or missing joint shock quadrants")
    rule_hash = stable_hash((limits, contracts, shocks, policy))
    state_hash = stable_hash((states, actual))
    proposal_hash = stable_hash((rule_hash, state_hash, proposed))
    verify(rule_claim, reviewer, "apex-portfolio-rules", "ACCOUNT_REVIEWER", rule_hash)
    verify(state_claim, observer, "apex-portfolio-state", "PAPER_OBSERVER", state_hash)
    verify(proposal_claim, researcher, "apex-portfolio-proposal", "RESEARCHER", proposal_hash)
    if not rule_claim.signed_ms <= state_claim.signed_ms <= proposal_claim.signed_ms <= now_ms:
        raise ValueError("review chronology")
    by_account = {a.account: a for a in limits}
    snapshots = {a.account: a for a in states}
    registry = {c.symbol: c for c in contracts}
    all_exposures = actual+proposed
    if (len(by_account) != len(limits) or set(snapshots) != set(by_account)
            or len(registry) != len(contracts)
            or len({p.identity for p in all_exposures}) != len(all_exposures)
            or any(p.account not in by_account or p.symbol not in registry
                   or registry[p.symbol].root != p.root for p in all_exposures)
            or any(p.state == "PROPOSED" for p in actual)
            or any(p.state != "PROPOSED" for p in proposed)):
        raise ValueError("portfolio roster mismatch")
    blockers: set[str] = set()
    if max(s.observed_ms for s in states)-min(s.observed_ms for s in states) > (
        policy.max_snapshot_skew_ms
    ):
        blockers.add("CROSS_ACCOUNT_SNAPSHOT_SKEW")
    accounts: list[AccountRisk] = []
    for account, rule in sorted(by_account.items()):
        snapshot = snapshots[account]
        rows = [p for p in all_exposures if p.account == account]
        local: set[str] = set()
        if not rule.valid_from_ms <= now_ms < rule.expires_ms:
            local.add("EXPIRED_RULES")
        if (not 0 <= now_ms-snapshot.observed_ms <= policy.max_age_ms
                or snapshot.observed_ms > state_claim.signed_ms or not snapshot.reconciled):
            local.add("STALE_OR_UNRECONCILED")
        # PAPER_OBSERVER cannot establish live account state, even with a
        # valid signature; explicitly block live accounts from this dossier.
        if rule.environment != "PAPER":
            local.add("LIVE_ACCOUNT_UNVERIFIED")
        if (sum(p.state == "POSITION" for p in rows) != snapshot.position_count
                or sum(p.state == "WORKING" for p in rows) != snapshot.working_count):
            local.add("ROSTER_COUNT_MISMATCH")
        if any(not registry[p.symbol].start_ms <= now_ms < registry[p.symbol].end_ms for p in rows):
            local.add("CONTRACT_NOT_ACTIVE")
        nq = sum(p.quantity*(1 if p.root.startswith("M") else 10) for p in rows
                 if p.root in ("NQ", "MNQ"))
        es = sum(p.quantity*(1 if p.root.startswith("M") else 10) for p in rows
                 if p.root in ("ES", "MES"))
        losses: list[int] = []
        for shock in shocks:
            # No gains credited against other legs. Working/proposed orders
            # can fill adversely; do not assume cancellation or hedge offsets.
            losses.append(sum(p.quantity*TICK_CENTS[p.root]*(
                max(0, -p.side*(shock.nq_ticks if p.root in ("NQ", "MNQ") else shock.es_ticks))
                + policy.friction_ticks) for p in rows))
        worst = max(losses)
        remaining = snapshot.buffer_cents-worst
        if nq+es > rule.max_micro_equivalent:
            local.add("ACCOUNT_GROSS_CAP")
        if worst > rule.max_stress_cents or remaining < rule.minimum_buffer_cents:
            local.add("ACCOUNT_STRESS_OR_BUFFER")
        accounts.append(AccountRisk(account, nq+es, nq, es, tuple(losses), worst, remaining,
                                    tuple(sorted(local))))
        blockers.update(f"{account}:{value}" for value in local)
    gross = sum(a.gross_micro_equivalent for a in accounts)
    # Sum standalone worst cases across accounts: intentionally no offset
    # even when separate accounts have different worst joint shock.
    global_worst = sum(a.worst_stress_cents for a in accounts)
    if gross > policy.max_global_micro_equivalent:
        blockers.add("GLOBAL_GROSS_CAP")
    if max(sum(a.nq_micro_equivalent for a in accounts),
           sum(a.es_micro_equivalent for a in accounts)) > policy.max_index_micro_equivalent:
        blockers.add("GLOBAL_INDEX_CONCENTRATION")
    if global_worst > policy.max_global_stress_cents:
        blockers.add("GLOBAL_STRESS_CAP")
    status = "BLOCKED" if blockers else "PAPER_RISK_DOSSIER_READY_FOR_HUMAN_REVIEW"
    values = (stable_hash((rule_claim, state_claim, proposal_claim)), now_ms, tuple(accounts),
              global_worst, gross, tuple(sorted(blockers)), status)
    return GuardReport(*values, stable_hash(("apex-portfolio-guard-v1", values)))
