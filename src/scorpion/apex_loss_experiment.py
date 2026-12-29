"""Preassigned matched-pair paper experiments on complete reconciled campaigns.

Exact sign-randomization inference is conditional on genuine random allocation,
no interference and consistent treatment. Signatures do not establish those
assumptions or validate live profitability. No strategy is promoted here.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .apex_attestation import Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_loss_memory import Memory
from .apex_paper_lifecycle import GENESIS, Campaign
from .provenance import stable_hash


def neutral(c: Campaign) -> str:
    return stable_hash(replace(c, strategy_sha256=GENESIS))


@dataclass(frozen=True, slots=True)
class Pair:
    first_sha256: str
    second_sha256: str

    def __post_init__(self) -> None:
        digest(self.first_sha256)
        digest(self.second_sha256)
        if self.first_sha256 == self.second_sha256:
            raise ValueError("distinct randomized slots")


@dataclass(frozen=True, slots=True)
class Design:
    reference_strategy_sha256: str
    candidate_strategy_sha256: str
    proposal_sha256: str
    seed_commitment_sha256: str
    pairs: tuple[Pair, ...]
    clip_cents: int
    minimum_delta_cents: int
    alpha_bps: int
    max_pair_loss_increase_cents: int
    max_pair_net_shortfall_cents: int

    def __post_init__(self) -> None:
        for h in (self.reference_strategy_sha256, self.candidate_strategy_sha256,
                  self.proposal_sha256, self.seed_commitment_sha256):
            digest(h)
        if self.reference_strategy_sha256 == self.candidate_strategy_sha256:
            raise ValueError("distinct treatment strategies")
        slots = [s for p in self.pairs for s in (p.first_sha256, p.second_sha256)]
        if not 6 <= len(self.pairs) <= 16 or len(set(slots)) != len(slots):
            raise ValueError("bounded nonoverlapping pair roster")
        integer(self.clip_cents, 1, 10**12)
        integer(self.minimum_delta_cents, 1, self.clip_cents*len(self.pairs))
        integer(self.alpha_bps, 1, 1000)
        integer(self.max_pair_loss_increase_cents, 0, 10**12)
        integer(self.max_pair_net_shortfall_cents, 0, 10**12)


@dataclass(frozen=True, slots=True)
class Allocation:
    seed_hex: str
    design_sha256: str

    def __post_init__(self) -> None:
        digest(self.seed_hex)
        digest(self.design_sha256)


def first_is_candidate(allocation: Allocation, index: int) -> bool:
    integer(index, 0, 15)
    return int(stable_hash(("apex-pair-allocation-v1", allocation, index))[-1], 16)%2 == 1


@dataclass(frozen=True, slots=True)
class PairResult:
    baseline_campaign_sha256: str
    candidate_campaign_sha256: str
    baseline_net_cents: int
    candidate_net_cents: int
    baseline_gross_loss_cents: int
    candidate_gross_loss_cents: int
    baseline_episodes: int
    candidate_episodes: int
    clipped_delta_cents: int
    raw_delta_cents: int


@dataclass(frozen=True, slots=True)
class Report:
    design_sha256: str
    allocation_sha256: str
    archive_sha256: str
    pairs: tuple[PairResult, ...]
    raw_delta_cents: int
    clipped_delta_cents: int
    exact_one_sided_tail_count: int
    exact_randomization_count: int
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "CONDITIONAL_RANDOMIZED_PAPER_RESEARCH_ONLY"
    proves_random_seed_unmanipulated: bool = False
    establishes_live_causal_effect: bool = False
    authorizes_strategy_promotion: bool = False
    authorizes_orders: bool = False


def exact_tail(deltas: tuple[int, ...]) -> tuple[int, int]:
    """Enumerate all paired sign assignments under the sharp no-effect null."""
    if not 1 <= len(deltas) <= 16:
        raise ValueError("sign enumeration bound")
    target = sum(deltas)
    # Iterative doubling avoids recomputing O(n) sums per permutation.
    distribution = [0]
    for d in deltas:
        distribution = [x+d for x in distribution]+[x-d for x in distribution]
    return sum(x >= target for x in distribution), len(distribution)


def evaluate(design: Design, seal: Claim, custodian: TrustKey, allocation: Allocation,
             allocation_claim: Claim, randomizer: TrustKey, memory: Memory,
             campaigns: tuple[Campaign, ...], account_seal: Claim,
             account_reviewer: TrustKey, observer: TrustKey, now_ms: int) -> Report:
    distinct_keys(custodian, randomizer, account_reviewer, observer)
    pin = stable_hash(design)
    verify(seal, custodian, "apex-loss-experiment-design", "CUSTODIAN", pin)
    verify(allocation_claim, randomizer, "apex-loss-experiment-randomization", "RESEARCHER",
           stable_hash(allocation))
    if (allocation.design_sha256 != pin
            or stable_hash(("apex-random-seed-v1", allocation.seed_hex))
            != design.seed_commitment_sha256
            or len(campaigns) != 2*len(design.pairs) or len(memory.records) != len(campaigns)
            or not seal.signed_ms <= allocation_claim.signed_ms <= account_seal.signed_ms
            < campaigns[0].starts_ms
            or memory.head_signed_ms > now_ms
            or memory.authorizes_orders):
        raise ValueError("sealed complete randomized trial required")
    rows = []
    blockers = set()
    for index, pair in enumerate(design.pairs):
        a, b = campaigns[index*2:index*2+2]
        ra, rb = memory.records[index*2:index*2+2]
        if ((neutral(a), neutral(b)) != (pair.first_sha256, pair.second_sha256)
                or (stable_hash(a), stable_hash(b)) != (ra.campaign_sha256, rb.campaign_sha256)
                or not a.expires_ms < b.starts_ms
                or (a.account, a.venue) != (b.account, b.venue)):
            raise ValueError("trial pair scope")
        if first_is_candidate(allocation, index):
            baseline, candidate, br, cr = b, a, rb, ra
        else:
            baseline, candidate, br, cr = a, b, ra, rb
        if ((baseline.strategy_sha256, candidate.strategy_sha256) != (
                design.reference_strategy_sha256, design.candidate_strategy_sha256)
                or any(r.strategy_sha256 != baseline.strategy_sha256 for r in br.rows)
                or any(r.strategy_sha256 != candidate.strategy_sha256 for r in cr.rows)):
            raise ValueError("randomized treatment crossover")
        # Include no-fill campaigns as zero: no post-assignment filtering.
        bn = sum(r.episode.net_cents for r in br.rows)
        cn = sum(r.episode.net_cents for r in cr.rows)
        bl = -sum(min(0, r.episode.net_cents) for r in br.rows)
        cl = -sum(min(0, r.episode.net_cents) for r in cr.rows)
        delta = cn-bn
        if cl-bl > design.max_pair_loss_increase_cents:
            blockers.add("PAIR_GROSS_LOSS_INCREASE")
        if delta < -design.max_pair_net_shortfall_cents:
            blockers.add("PAIR_NET_SHORTFALL")
        rows.append(PairResult(stable_hash(baseline), stable_hash(candidate), bn, cn, bl, cl,
                               len(br.rows), len(cr.rows),
                               max(-design.clip_cents, min(design.clip_cents, delta)), delta))
    raw = sum(r.raw_delta_cents for r in rows)
    clipped = sum(r.clipped_delta_cents for r in rows)
    k, n = exact_tail(tuple(r.clipped_delta_cents for r in rows))
    if clipped < design.minimum_delta_cents or raw < design.minimum_delta_cents:
        blockers.add("TRIAL_EFFECT_FLOOR")
    if k*10000 > design.alpha_bps*n:
        blockers.add("INSUFFICIENT_RANDOMIZATION_EVIDENCE")
    if sum(r.baseline_episodes for r in rows) == 0 or sum(r.candidate_episodes for r in rows) == 0:
        blockers.add("EMPTY_TREATMENT_ARM")
    fields = (pin, stable_hash((allocation, allocation_claim)), memory.report_sha256,
              tuple(rows), raw, clipped, k, n, tuple(sorted(blockers)),
              "REJECTED" if blockers else "CONDITIONAL_TRIAL_EVIDENCE_FOR_RESEARCH_REVIEW")
    return Report(*fields, stable_hash(("apex-loss-experiment-v1", fields)))
