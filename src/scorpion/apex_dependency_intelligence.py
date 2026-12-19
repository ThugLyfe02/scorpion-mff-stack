"""Anchored research dependency, challenge and invalidation diagnostics.

No conclusions become economic truth because they are signed or repeated.
No strategy promotion, automatic scheduling or trading authority.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction

from .apex_agent_memory import EvidenceCampaign, memory
from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Hypothesis:
    identity: str
    depends: tuple[str, ...]
    experiments: tuple[str, ...]
    repair_units: int

    def __post_init__(self) -> None:
        identifier(self.identity)
        if (self.depends != tuple(sorted(set(self.depends))) or self.identity in self.depends
                or len(self.depends) > 64 or not 1 <= len(self.experiments) <= 64
                or self.experiments != tuple(sorted(set(self.experiments)))):
            raise ValueError("hypothesis scope")
        for d in self.depends:
            identifier(d)
        for e in self.experiments:
            digest(e)
        integer(self.repair_units, 1, 100_000)


@dataclass(frozen=True, slots=True)
class Protocol:
    campaign_sha256s: tuple[str, ...]
    hypotheses: tuple[Hypothesis, ...]
    challenger_keys: tuple[str, ...]
    min_reviewers: int
    min_observers: int
    max_evidence_age_ms: int

    def __post_init__(self) -> None:
        if (not 1 <= len(self.campaign_sha256s) <= 32
                or self.campaign_sha256s != tuple(sorted(set(self.campaign_sha256s)))
                or not 1 <= len(self.hypotheses) <= 256
                or not 1 <= len(self.challenger_keys) <= 8
                or self.challenger_keys != tuple(sorted(set(self.challenger_keys)))):
            raise ValueError("protocol roster")
        for h in self.campaign_sha256s:
            digest(h)
        for k in self.challenger_keys:
            identifier(k)
        integer(self.min_reviewers, 1, 32)
        integer(self.min_observers, 1, 32)
        integer(self.max_evidence_age_ms, 1, 365*86_400_000)
        ids = {h.identity for h in self.hypotheses}
        if len(ids) != len(self.hypotheses) or any(not set(h.depends) <= ids
                                                  for h in self.hypotheses):
            raise ValueError("hypothesis dependency scope")
        if len(_topological(ids, tuple((d, h.identity) for h in self.hypotheses
                                      for d in h.depends))) != len(ids):
            raise ValueError("cyclic hypothesis graph")


@dataclass(frozen=True, slots=True)
class Challenge:
    hypothesis: str
    memory_sha256: str
    anchor_set_sha256: str
    evidence_sha256: str
    disposition: str

    def __post_init__(self) -> None:
        identifier(self.hypothesis)
        for h in (self.memory_sha256, self.anchor_set_sha256, self.evidence_sha256):
            digest(h)
        if self.disposition not in ("DECLARED_SUPPORT", "REFUTED", "INCONCLUSIVE"):
            raise ValueError("challenge disposition")


@dataclass(frozen=True, slots=True)
class Experiment:
    identity: str
    reviewed_occurrences: int
    distinct_reviewers: int
    distinct_observers: int
    blockers: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Node:
    identity: str
    direct_blockers: tuple[tuple[str, str], ...]
    inherited_blockers: tuple[tuple[str, str], ...]
    status: str


@dataclass(frozen=True, slots=True)
class Repair:
    origin: str
    reason: str
    affected_hypotheses: tuple[str, ...]
    declared_work_units: int
    affected_per_unit: Rational


@dataclass(frozen=True, slots=True)
class Report:
    protocol_sha256: str
    memory_sha256: str
    anchor_set_sha256: str
    experiments: tuple[Experiment, ...]
    nodes: tuple[Node, ...]
    repair_frontier: tuple[Repair, ...]
    cyclic_or_downstream_experiments: tuple[str, ...]
    report_sha256: str
    authority: str = "RESEARCH_DEPENDENCY_DIAGNOSTICS_ONLY"
    establishes_economic_validity: bool = False
    establishes_independent_replication: bool = False
    authorizes_scheduling: bool = False
    authorizes_orders: bool = False


def _topological(ids: set[str], edges: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    incoming = dict.fromkeys(ids, 0)
    children: dict[str, list[str]] = {i: [] for i in ids}
    for a, b in edges:
        incoming[b] += 1
        children[a].append(b)
    q = deque(sorted(i for i in ids if not incoming[i]))
    order: list[str] = []
    while q:
        a = q.popleft()
        order.append(a)
        for b in sorted(children[a]):
            incoming[b] -= 1
            if not incoming[b]:
                q.append(b)
    return tuple(order)


def analyze(protocol: Protocol, seal: Claim, custodian: TrustKey,
            campaigns: tuple[EvidenceCampaign, ...], challenges: tuple[tuple[Challenge, Claim], ...],
            keys: dict[str, TrustKey], now_ms: int) -> Report:
    integer(now_ms, 1, MAX_MS)
    pin = stable_hash(protocol)
    verify(seal, custodian, "apex-dependency-protocol", "CUSTODIAN", pin)
    if (keys.get(custodian.key_id) != custodian
            or tuple(sorted(stable_hash(b.campaign) for b in campaigns)) !=
            protocol.campaign_sha256s
            or any(seal.signed_ms > b.seal.signed_ms for b in campaigns)):
        raise ValueError("sealed campaign roster or chronology")
    critics = tuple(keys[k] for k in protocol.challenger_keys)
    distinct_keys(custodian, *critics)
    sources = {k.public_hex for b in campaigns for k in (b.custodian, b.reviewer, b.observer)}
    if any(k.role != "RESEARCHER" or k.public_hex in sources for k in critics):
        raise ValueError("challenge identity separation")
    graph = memory(campaigns, keys, now_ms)
    anchors = stable_hash(tuple(sorted((stable_hash(b.campaign), stable_hash(b.chain[-1]))
                                       for b in campaigns)))
    latest = max(b.chain[-1].claim.signed_ms for b in campaigns)
    seen = {(h.identity, k.key_id) for h in protocol.hypotheses for k in critics}
    if len(challenges) > len(seen):
        raise ValueError("challenge roster bound")
    verdicts: dict[tuple[str, str], str] = {}
    for c, claim in challenges:
        scope = (c.hypothesis, claim.key_id)
        if scope not in seen or scope in verdicts:
            raise ValueError("duplicate or foreign challenge")
        verify(claim, keys[claim.key_id], "apex-dependency-challenge", "RESEARCHER",
               stable_hash((pin, c)))
        if not seal.signed_ms <= claim.signed_ms <= now_ms:
            raise ValueError("challenge chronology")
        if (c.memory_sha256 != graph.report_sha256 or c.anchor_set_sha256 != anchors
                or claim.signed_ms < latest
                or now_ms-claim.signed_ms > protocol.max_evidence_age_ms):
            verdicts[scope] = "STALE_CHALLENGE"
        else:
            verdicts[scope] = c.disposition
    observed: dict[str, list[tuple[str, str]]] = {}
    reviewed_counts: dict[str, int] = {}
    for b in campaigns:
        for task, o in zip(b.campaign.tasks, b.chain[-1].anchor.outcomes, strict=True):
            e = stable_hash((task.mode, task.input_sha256))
            if o.state == "REVIEWED":
                reviewed_counts[e] = reviewed_counts.get(e, 0)+1
                if (o.completed_ms is not None and
                        now_ms-o.completed_ms <= protocol.max_evidence_age_ms):
                    observed.setdefault(e, []).append((b.reviewer.public_hex,
                                                       b.observer.public_hex))
    ids = {n.experiment_sha256 for n in graph.nodes}
    ordered = _topological(ids, graph.edges)
    cyclic = tuple(sorted(ids-set(ordered)))
    direct: dict[str, set[tuple[str, str]]] = {}
    for n in graph.nodes:
        e = n.experiment_sha256
        blockers: set[tuple[str, str]] = set()
        if n.conflict:
            blockers.add((e, "CONFLICTING_ANCHORED_RESULTS"))
        if "REJECTED" in n.states:
            blockers.add((e, "DECLARED_REJECTION"))
        pairs = observed.get(e, [])
        if len({r for r, _ in pairs}) < protocol.min_reviewers:
            blockers.add((e, "INSUFFICIENT_FRESH_REVIEWER_KEYS"))
        if len({o for _, o in pairs}) < protocol.min_observers:
            blockers.add((e, "INSUFFICIENT_FRESH_OBSERVER_KEYS"))
        if e in cyclic:
            blockers.add((e, "CYCLE_OR_DOWNSTREAM_IN_COLLAPSED_GRAPH"))
        direct[e] = blockers
    parents: dict[str, list[str]] = {e: [] for e in ids}
    for a, b_id in graph.edges:
        parents[b_id].append(a)
    # Cyclic and downstream nodes are quarantined, never passed as reviewed.
    for e in ordered:
        for parent in parents[e]:
            direct[e].update(direct[parent])
    exps = tuple(Experiment(e, reviewed_counts.get(e, 0),
                            len({r for r, _ in observed.get(e, [])}),
                            len({o for _, o in observed.get(e, [])}),
                            tuple(sorted(direct[e]))) for e in sorted(ids))
    hmap = {h.identity: h for h in protocol.hypotheses}
    horder = _topological(set(hmap), tuple((d, h.identity) for h in protocol.hypotheses
                                         for d in h.depends))
    nodes: dict[str, Node] = {}
    impacts: dict[tuple[str, str], set[str]] = {}
    for hid in horder:
        h = hmap[hid]
        own: set[tuple[str, str]] = set()
        for e in h.experiments:
            own.update(direct.get(e, {(e, "EXPERIMENT_NOT_REGISTERED")}))
        for k in protocol.challenger_keys:
            v = verdicts.get((hid, k), "MISSING_CHALLENGE")
            if v != "DECLARED_SUPPORT":
                own.add((hid, v))
        inherited = {b for d in h.depends for b in
                     (*nodes[d].direct_blockers, *nodes[d].inherited_blockers)}
        for cause in own | inherited:
            impacts.setdefault(cause, set()).add(hid)
        nodes[hid] = Node(hid, tuple(sorted(own)), tuple(sorted(inherited-own)),
                          "RESEARCH_REVIEW_REQUIRED" if own or inherited
                          else "DECLARED_EVIDENCE_REVIEWED")
    repairs: list[Repair] = []
    for (origin, reason), affected in impacts.items():
        # Shared causes are counted once; declared units are a proxy, not cost.
        work = min(hmap[h].repair_units for h in affected)
        repairs.append(Repair(origin, reason, tuple(sorted(affected)), work,
                              Rational.of(Fraction(len(affected), work))))
    repairs.sort(key=lambda r: (-Fraction(r.affected_per_unit.numerator,
                                         r.affected_per_unit.denominator), r.origin, r.reason))
    values = (pin, graph.report_sha256, anchors, exps,
              tuple(nodes[h] for h in sorted(nodes)), tuple(repairs), cyclic)
    return Report(*values, stable_hash(("apex-dependency-intelligence-v1", values)))
