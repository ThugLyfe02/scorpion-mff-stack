"""Signed research checkpoints and cross-campaign exact-input memory.

An externally retained latest anchor detects regression relative to that anchor.
Neither a signature nor a matching replay proves economic alpha.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import integer
from .apex_research_agent import Campaign, Outcome, Queue, _binding
from .provenance import stable_hash

GENESIS = "0"*64
TRANSITIONS = {
    "PENDING": {"PENDING", "RESERVED", "COMPLETE", "FAILED", "REVIEWED", "REJECTED"},
    "RESERVED": {"RESERVED", "COMPLETE", "FAILED", "REVIEWED", "REJECTED"},
    "COMPLETE": {"COMPLETE", "REVIEWED", "REJECTED"},
    "FAILED": {"FAILED"}, "REVIEWED": {"REVIEWED"}, "REJECTED": {"REJECTED"},
}


@dataclass(frozen=True, slots=True)
class Anchor:
    binding_sha256: str
    ordinal: int
    prior_sha256: str
    observed_ms: int
    outcomes: tuple[Outcome, ...]

    def __post_init__(self) -> None:
        digest(self.binding_sha256)
        digest(self.prior_sha256)
        integer(self.ordinal, 1, 256)
        integer(self.observed_ms, 1, MAX_MS)
        if (self.ordinal == 1) != (self.prior_sha256 == GENESIS):
            raise ValueError("anchor predecessor")


@dataclass(frozen=True, slots=True)
class SignedAnchor:
    anchor: Anchor
    claim: Claim


def _validate(c: Campaign, a: Anchor) -> None:
    if tuple(o.task for o in a.outcomes) != tuple(t.identity for t in c.tasks):
        raise ValueError("anchor task roster")
    consumed = attempts = 0
    for t, o in zip(c.tasks, a.outcomes, strict=True):
        if o.input_sha256 != t.input_sha256 or o.state not in TRANSITIONS:
            raise ValueError("anchor task scope")
        if o.state == "PENDING":
            if (o.charged_units != 0 or o.started_ms is not None
                    or o.completed_ms is not None or o.output_sha256 is not None):
                raise ValueError("pending anchor evidence")
            continue
        attempts += 1
        consumed += t.work_units
        if o.charged_units != t.work_units or o.started_ms is None:
            raise ValueError("anchor reservation")
        integer(o.started_ms, 1, min(a.observed_ms, c.expires_ms-1))
        if o.state == "RESERVED":
            if o.completed_ms is not None:
                raise ValueError("reserved completion")
        else:
            integer(o.completed_ms, o.started_ms, a.observed_ms)
        if o.state in ("COMPLETE", "REVIEWED", "REJECTED"):
            if o.output_sha256 is None:
                raise ValueError("anchor result missing")
            digest(o.output_sha256)
        elif o.output_sha256 is not None:
            raise ValueError("unexpected anchor result")
    if consumed > c.max_units or attempts > c.max_attempts:
        raise ValueError("anchor budget")
    states = {o.task: o.state for o in a.outcomes}
    for t in c.tasks:
        if states[t.identity] != "PENDING" and any(states[d] != "REVIEWED" for d in t.depends):
            raise ValueError("anchor dependency")


def monotonic(prior: Anchor, current: Anchor) -> None:
    if (current.binding_sha256 != prior.binding_sha256
            or current.observed_ms < prior.observed_ms
            or tuple(o.task for o in current.outcomes) != tuple(o.task for o in prior.outcomes)):
        raise ValueError("anchor scope or chronology")
    for old, new in zip(prior.outcomes, current.outcomes, strict=True):
        if (new.input_sha256 != old.input_sha256 or new.state not in TRANSITIONS[old.state]
                or (old.started_ms is not None and new.started_ms != old.started_ms)
                or (old.completed_ms is not None and new.completed_ms != old.completed_ms)
                or (old.output_sha256 is not None and new.output_sha256 != old.output_sha256)
                or (old.charged_units and new.charged_units != old.charged_units)):
            raise ValueError("research regression against retained checkpoint")


def verify_chain(c: Campaign, seal: Claim, custodian: TrustKey, reviewer: TrustKey,
                 observer: TrustKey, keys: dict[str, TrustKey],
                 chain: tuple[SignedAnchor, ...], now_ms: int) -> Anchor:
    binding = _binding(c, seal, custodian, reviewer, keys)
    distinct_keys(custodian, reviewer, observer)
    if keys.get(observer.key_id) != observer or not 1 <= len(chain) <= 256:
        raise ValueError("anchor observer or chain bound")
    prior: SignedAnchor | None = None
    for i, signed in enumerate(chain, 1):
        a = signed.anchor
        if (a.binding_sha256 != binding or a.ordinal != i
                or a.prior_sha256 != (GENESIS if prior is None else stable_hash(prior))
                or not seal.signed_ms <= a.observed_ms <= signed.claim.signed_ms <= now_ms):
            raise ValueError("anchor chain linkage")
        _validate(c, a)
        verify(signed.claim, observer, "apex-agent-checkpoint", "SOURCE_OBSERVER", stable_hash(a))
        if prior is not None:
            if a.observed_ms < prior.claim.signed_ms:
                raise ValueError("anchor predates predecessor signature")
            monotonic(prior.anchor, a)
        prior = signed
    return chain[-1].anchor


def snapshot(c: Campaign, seal: Claim, custodian: TrustKey, reviewer: TrustKey,
             observer: TrustKey, keys: dict[str, TrustKey], queue: Queue,
             chain: tuple[SignedAnchor, ...], now_ms: int) -> Anchor:
    binding = _binding(c, seal, custodian, reviewer, keys)
    distinct_keys(custodian, reviewer, observer)
    if (keys.get(observer.key_id) != observer or observer.role != "SOURCE_OBSERVER"
            or queue.campaign_sha256 != stable_hash(c) or now_ms < seal.signed_ms):
        raise ValueError("snapshot scope")
    a = Anchor(binding, len(chain)+1, stable_hash(chain[-1]) if chain else GENESIS,
               now_ms, queue.outcomes)
    _validate(c, a)
    if chain:
        old = verify_chain(c, seal, custodian, reviewer, observer, keys, chain, now_ms)
        if now_ms < chain[-1].claim.signed_ms:
            raise ValueError("checkpoint chronology")
        monotonic(old, a)
    return a


@dataclass(frozen=True, slots=True)
class EvidenceNode:
    experiment_sha256: str
    mode: str
    input_sha256: str
    occurrences: tuple[tuple[str, str, str], ...]
    output_sha256s: tuple[str, ...]
    states: tuple[str, ...]
    conflict: bool


@dataclass(frozen=True, slots=True)
class Memory:
    nodes: tuple[EvidenceNode, ...]
    edges: tuple[tuple[str, str], ...]
    repeated_inputs: int
    conflicting_outputs: int
    report_sha256: str
    authority: str = "ANCHORED_RESEARCH_MEMORY_ONLY"
    authorizes_orders: bool = False
    verifies_global_completeness: bool = False


@dataclass(frozen=True, slots=True)
class EvidenceCampaign:
    campaign: Campaign
    seal: Claim
    custodian: TrustKey
    reviewer: TrustKey
    observer: TrustKey
    chain: tuple[SignedAnchor, ...]


def memory(campaigns: tuple[EvidenceCampaign, ...], keys: dict[str, TrustKey],
           now_ms: int) -> Memory:
    if not 1 <= len(campaigns) <= 32:
        raise ValueError("campaign roster bound")
    seen: set[str] = set()
    rows: dict[str, list[tuple[str, str, Outcome, str]]] = {}
    edges: set[tuple[str, str]] = set()
    for bundle in campaigns:
        c = bundle.campaign
        identity = stable_hash(c)
        if identity in seen:
            raise ValueError("repeated campaign")
        seen.add(identity)
        a = verify_chain(c, bundle.seal, bundle.custodian, bundle.reviewer,
                         bundle.observer, keys, bundle.chain, now_ms)
        ids = {t.identity: stable_hash((t.mode, t.input_sha256)) for t in c.tasks}
        for t, o in zip(c.tasks, a.outcomes, strict=True):
            rows.setdefault(ids[t.identity], []).append((identity, t.identity, o, t.mode))
            edges.update((ids[d], ids[t.identity]) for d in t.depends)
    nodes = []
    for experiment, group in sorted(rows.items()):
        results = tuple(sorted({o.output_sha256 for _, _, o, _ in group
                                if o.output_sha256 is not None}))
        states = tuple(sorted({o.state for _, _, o, _ in group}))
        occurrences = tuple(sorted((c, t, o.state) for c, t, o, _ in group))
        nodes.append(EvidenceNode(experiment, group[0][3], group[0][2].input_sha256,
                                  occurrences, results, states,
                                  len(results) > 1 or {"REVIEWED", "REJECTED"} <= set(states)))
    values = (tuple(nodes), tuple(sorted(edges)), sum(len(n.occurrences)>1 for n in nodes),
              sum(n.conflict for n in nodes))
    return Memory(*values, stable_hash(("apex-anchored-memory-v1", values)))


@dataclass(frozen=True, slots=True)
class ResearchPriority:
    task: str
    prior_state: str
    declared_uncertainty_per_unit: str
    advisory_rank: int


def prioritize(c: Campaign, queue: Queue, history: Memory) -> tuple[ResearchPriority, ...]:
    """Advisory ranking: conflicts and unseen exact inputs precede repeat work."""
    if queue.campaign_sha256 != stable_hash(c):
        raise ValueError("priority campaign binding")
    states = {o.task: o.state for o in queue.outcomes}
    by_hash = {n.experiment_sha256: n for n in history.nodes}
    candidates = []
    for task in c.tasks:
        if (states[task.identity] != "PENDING"
                or any(states[d] != "REVIEWED" for d in task.depends)
                or queue.consumed_units+task.work_units > c.max_units
                or queue.attempts >= c.max_attempts):
            continue
        found = by_hash.get(stable_hash((task.mode, task.input_sha256)))
        rank = 0 if found and found.conflict else 1 if found is None else 2
        label = ("CONFLICT" if rank == 0 else "UNSEEN_EXACT_INPUT" if rank == 1
                 else "PREVIOUSLY_REGISTERED")
        score = Fraction(task.uncertainty_units, task.work_units)
        candidates.append((rank, -score, task.identity, label, score))
    return tuple(ResearchPriority(task, label, str(score), i)
                 for i, (_, _, task, label, score) in enumerate(sorted(candidates), 1))
