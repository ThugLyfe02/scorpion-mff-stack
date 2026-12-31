"""Mechanism-constrained genome creation, economic equivalence and decay diagnostics."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from itertools import combinations
from statistics import correlation, mean

from .ledger import DatasetIdentity, Event, IntegrityError, Lake, digest, utc

GENES = frozenset(
    {
        "universe",
        "trigger",
        "confirmation",
        "regime",
        "entry",
        "execution",
        "sizing",
        "exit",
        "hedge",
        "invalidation",
    }
)


@dataclass(frozen=True, slots=True)
class Mechanism:
    hypothesis: str
    beneficiaries: str
    counterparties: str
    enabling_conditions: tuple[str, ...]
    destructive_conditions: tuple[str, ...]
    falsification_experiment: str
    economic_family: str

    def validate(self) -> None:
        if (
            not all(
                x.strip()
                for x in (
                    self.hypothesis,
                    self.beneficiaries,
                    self.counterparties,
                    self.falsification_experiment,
                    self.economic_family,
                    *self.enabling_conditions,
                    *self.destructive_conditions,
                )
            )
            or not self.enabling_conditions
            or not self.destructive_conditions
        ):
            raise ValueError("mechanism must specify beneficiaries, destruction and falsification")


@dataclass(frozen=True, slots=True)
class Genome:
    genes: tuple[tuple[str, str], ...]
    mechanism: Mechanism
    economic_exposures: tuple[str, ...]
    parent: str = ""
    mutation_reason: str = ""

    def validate(self) -> None:
        self.mechanism.validate()
        keys = [k for k, _ in self.genes]
        if len(keys) != len(GENES) or frozenset(keys) != GENES:
            raise ValueError("all ten unique genome genes required")
        if any(not val.strip() for _, val in self.genes) or not self.economic_exposures:
            raise ValueError("nonempty genes and economic exposures required")
        if self.parent and not self.mutation_reason.strip():
            raise ValueError("mutation must have a financial hypothesis")

    @property
    def identity(self) -> str:
        self.validate()
        return digest(
            {
                "genes": sorted(self.genes),
                "mechanism": asdict(self.mechanism),
                "exposures": sorted(set(self.economic_exposures)),
            }
        )

    @property
    def family(self) -> str:
        # Deliberately ignores numeric execution/sizing/exit differences; it is a
        # conservative research deduplication hint, not proof of economic equivalence.
        genes = dict(self.genes)
        return digest(
            {
                "family": self.mechanism.economic_family.casefold().strip(),
                "universe": genes["universe"].casefold().strip(),
                "trigger": genes["trigger"].casefold().strip(),
                "exposures": sorted({x.casefold().strip() for x in self.economic_exposures}),
            }
        )


def mutate(
    genome: Genome,
    gene: str,
    value: str,
    *,
    reason: str,
    mechanism: Mechanism,
) -> Genome:
    if gene not in GENES or not value.strip() or not reason.strip():
        raise ValueError("mutation requires known gene, value and hypothesis")
    old = dict(genome.genes)
    if old[gene] == value:
        raise ValueError("mutation is unchanged")
    old[gene] = value
    child = replace(
        genome,
        genes=tuple(sorted(old.items())),
        mechanism=mechanism,
        parent=genome.identity,
        mutation_reason=reason,
    )
    child.validate()
    return child


def register(
    lake: Lake,
    genome: Genome,
    identity: DatasetIdentity,
    *,
    now: datetime | None = None,
    retest_reason: str = "",
) -> str:
    key = genome.identity
    existing = {str(r.body["subject"]): r for r in lake.records(kind="GENOME")}
    if key in existing:
        return existing[key].event_id
    if genome.parent and genome.parent not in existing:
        raise IntegrityError("parent genome missing")
    dead = [
        r for r in lake.records(kind="FALSIFICATION") if r.body["payload"]["family"] == genome.family
    ]
    if dead and not retest_reason.strip():
        raise IntegrityError("economic family previously falsified; preregister a new rationale")
    if dead and any(r.body["payload"]["identity"] == identity.key() for r in dead):
        raise IntegrityError("cannot retest failed family on identical evidence")
    stamp = utc(now or datetime.now(UTC))
    return lake.append(
        [
            Event(
                "GENOME",
                "alpha",
                key,
                key,
                stamp,
                stamp,
                "OBSERVED",
                {
                    "genome": asdict(genome),
                    "family": genome.family,
                    "identity": identity.key(),
                    "retest_reason": retest_reason,
                    "state": "RESEARCH_CANDIDATE",
                },
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


def bury(
    lake: Lake,
    genome_id: str,
    reason: str,
    experiment_evidence: str,
    identity: DatasetIdentity,
    *,
    now: datetime | None = None,
) -> str:
    if not reason.strip():
        raise ValueError("falsification reason required")
    evidence = lake.get(experiment_evidence)
    if evidence.body["kind"] not in {"RESEARCH", "REPLICATION", "OUTCOME"}:
        raise IntegrityError("falsification requires experiment evidence")
    if evidence.body["subject"] != genome_id:
        raise IntegrityError("experiment evidence is not about this genome")
    matches = [r for r in lake.records(kind="GENOME") if r.body["subject"] == genome_id]
    if len(matches) != 1:
        raise IntegrityError("genome not registered")
    family = matches[0].body["payload"]["family"]
    stamp = utc(now or datetime.now(UTC))
    payload = {
        "family": family,
        "reason": reason,
        "evidence": experiment_evidence,
        "identity": identity.key(),
    }
    source_id = digest(payload)
    previous = [r for r in lake.records(kind="FALSIFICATION") if r.body["source_id"] == source_id]
    if previous:
        return previous[0].event_id
    return lake.append(
        [
            Event(
                "FALSIFICATION",
                "alpha",
                source_id,
                genome_id,
                stamp,
                stamp,
                evidence.body["provenance"],
                payload,
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


@dataclass(frozen=True, slots=True)
class ReturnSeries:
    strategy: str
    returns: dict[str, float]
    signals: frozenset[str]
    factors: frozenset[str]
    failures: frozenset[str]
    regimes: frozenset[str]
    liquidity: frozenset[str]
    crowding: frozenset[str]


def _overlap(a: frozenset[str], b: frozenset[str]) -> float | None:
    return len(a & b) / len(a | b) if a | b else None


def _correlation(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3 or len(set(a)) <= 1 or len(set(b)) <= 1:
        return None
    return correlation(a, b)


def _drawdowns(values: list[float]) -> list[float]:
    cumulative = 0.0
    peak = 0.0
    result = []
    for value in values:
        cumulative += value
        peak = max(peak, cumulative)
        result.append(cumulative - peak)
    return result


@dataclass(frozen=True, slots=True)
class AlphaEdge:
    left: str
    right: str
    matched_days: int
    correlation: float | None
    drawdown_correlation: float | None
    signal_overlap: float | None
    factor_overlap: float | None
    failure_overlap: float | None
    regime_overlap: float | None
    liquidity_overlap: float | None
    crowding_overlap: float | None
    shared_failure_modes: tuple[str, ...]
    dependent: bool
    incomplete: bool


def alpha_graph(series: tuple[ReturnSeries, ...], *, minimum_days: int = 20) -> tuple[AlphaEdge, ...]:
    if minimum_days < 3 or len({r.strategy for r in series}) != len(series):
        raise ValueError("invalid graph universe")
    if any(not math.isfinite(v) for r in series for v in r.returns.values()):
        raise ValueError("nonfinite aligned return")
    edges = []
    for a, b in combinations(sorted(series, key=lambda x: x.strategy), 2):
        days = sorted(a.returns.keys() & b.returns.keys())
        av, bv = [a.returns[d] for d in days], [b.returns[d] for d in days]
        corr = _correlation(av, bv) if len(days) >= minimum_days else None
        dd = _correlation(_drawdowns(av), _drawdowns(bv)) if len(days) >= minimum_days else None
        signal, factor, failure, regime, liquidity, crowding = (
            _overlap(getattr(a, k), getattr(b, k))
            for k in ("signals", "factors", "failures", "regimes", "liquidity", "crowding")
        )
        shared = tuple(sorted(a.failures & b.failures))
        measures = (corr, dd, signal, factor, failure, regime, liquidity, crowding)
        dependent = bool(shared) or any(v is not None and v >= 0.65 for v in measures)
        edges.append(
            AlphaEdge(
                a.strategy,
                b.strategy,
                len(days),
                corr,
                dd,
                signal,
                factor,
                failure,
                regime,
                liquidity,
                crowding,
                shared,
                dependent,
                any(v is None for v in measures),
            )
        )
    return tuple(edges)


def dependency_clusters(
    strategies: tuple[str, ...],
    edges: tuple[AlphaEdge, ...],
) -> tuple[tuple[str, ...], ...]:
    """Unknown evidence is conservatively grouped, not deemed independent."""
    groups = {s: {s} for s in strategies}
    for e in edges:
        if e.dependent or e.incomplete:
            merged = groups[e.left] | groups[e.right]
            for key in merged:
                groups[key] = merged
    return tuple(sorted({tuple(sorted(group)) for group in groups.values()}))


@dataclass(frozen=True, slots=True)
class DecayEstimate:
    days: int
    recent_edge: float | None
    baseline_edge: float | None
    half_life_days: float | None
    status: str


def alpha_decay(daily_edge: tuple[float, ...], *, minimum_days: int = 40) -> DecayEstimate:
    """Windowed diagnostic, not a confidence interval or forecast of future profits."""
    if minimum_days < 10 or any(not math.isfinite(x) for x in daily_edge):
        raise ValueError("invalid edge history")
    n = len(daily_edge)
    if n < minimum_days:
        return DecayEstimate(n, None, None, None, "INSUFFICIENT")
    width = n // 2
    baseline, recent = mean(daily_edge[:width]), mean(daily_edge[-width:])
    if baseline <= 0:
        return DecayEstimate(n, recent, baseline, None, "NO_POSITIVE_BASELINE")
    if recent <= 0:
        return DecayEstimate(n, recent, baseline, None, "EDGE_REVERSED")
    if recent >= baseline:
        return DecayEstimate(n, recent, baseline, None, "NO_OBSERVED_DECAY")
    half = width * math.log(2) / math.log(baseline / recent)
    return DecayEstimate(n, recent, baseline, half, "DECAYING" if recent < baseline / 2 else "WATCH")
