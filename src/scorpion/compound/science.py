"""Scientific peer-review and compute allocation, with bounded research authority."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from statistics import mean

from .ledger import Event, IntegrityError, Lake, digest, require_digest, utc

ROLES = frozenset(
    {
        "hypothesis_generator",
        "skeptic",
        "statistician",
        "microstructure",
        "risk",
        "execution",
        "replication",
        "red_team",
    }
)
REQUIRED = ROLES - {"hypothesis_generator"}
ALLOWED_ACTIONS = frozenset(
    {
        "PROPOSE",
        "BENCHMARK",
        "TEST",
        "ADVERSARIAL_TEST",
        "SHADOW",
        "RECOMMEND_RESEARCH",
    }
)


def require_research_action(action: str) -> None:
    if action not in ALLOWED_ACTIONS:
        raise PermissionError("action outside constitutional research authority")


@dataclass(frozen=True, slots=True)
class Forecast:
    experiment_id: str
    researcher: str
    role: str
    probability: float
    criterion_hash: str


def forecast(lake: Lake, vote: Forecast, *, now: datetime | None = None) -> str:
    if not 0 <= vote.probability <= 1 or vote.role not in ROLES or not vote.researcher.strip():
        raise ValueError("invalid research forecast")
    require_digest(vote.criterion_hash)
    if any(r.body["subject"] == vote.experiment_id for r in lake.records(kind="RESEARCH")):
        raise IntegrityError("experiment already resolved")
    stamp = utc(now or datetime.now(UTC))
    source_id = digest([vote.experiment_id, vote.researcher])
    prior = [r for r in lake.records(kind="FORECAST") if r.body["source_id"] == source_id]
    if prior:
        if prior[0].body["payload"] != asdict(vote):
            raise IntegrityError("forecast cannot be changed")
        return prior[0].event_id
    return lake.append(
        [
            Event(
                "FORECAST",
                "science",
                source_id,
                vote.experiment_id,
                stamp,
                stamp,
                "OBSERVED",
                asdict(vote),
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


@dataclass(frozen=True, slots=True)
class Review:
    researcher: str
    role: str
    accepts: bool
    evidence_hash: str
    critique: str


@dataclass(frozen=True, slots=True)
class Replication:
    researcher: str
    implementation_hash: str
    dataset_hash: str
    criterion_hash: str
    outcome: bool
    independently_attested: bool
    effect_size: float


@dataclass(frozen=True, slots=True)
class ScientificVerdict:
    status: str
    missing_roles: tuple[str, ...]
    blockers: tuple[str, ...]
    execution_authority: bool = False


def peer_review(
    proposer: str,
    criterion_hash: str,
    reviews: tuple[Review, ...],
    replications: tuple[Replication, ...],
    *,
    effect_tolerance: float = 0.25,
) -> ScientificVerdict:
    require_digest(criterion_hash)
    if not 0 <= effect_tolerance <= 1:
        raise ValueError("invalid tolerance")
    blockers = []
    for r in reviews:
        require_digest(r.evidence_hash)
        if not r.critique.strip() or r.role not in ROLES:
            raise ValueError("invalid review")
    reviewers = {r.researcher for r in reviews}
    if len(reviewers) != len(reviews) or proposer in reviewers:
        blockers.append("REVIEWER_INDEPENDENCE")
    missing = tuple(sorted(REQUIRED - {r.role for r in reviews}))
    if any(not r.accepts for r in reviews):
        blockers.append("ADVERSARIAL_OBJECTION")
    for replica in replications:
        for hash_value in (replica.implementation_hash, replica.dataset_hash, replica.criterion_hash):
            require_digest(hash_value)
        if not math.isfinite(replica.effect_size):
            raise ValueError("invalid replication metric")
    if (
        len(replications) < 2
        or len({r.researcher for r in replications}) != len(replications)
        or len({r.implementation_hash for r in replications}) < 2
        or len({r.dataset_hash for r in replications}) < 2
        or proposer in {r.researcher for r in replications}
        or any(
            not r.independently_attested or not r.outcome or r.criterion_hash != criterion_hash
            for r in replications
        )
    ):
        blockers.append("INDEPENDENT_REPLICATION_NOT_ESTABLISHED")
    elif replications:
        vals = [r.effect_size for r in replications]
        if min(vals) <= 0 or (max(vals) - min(vals)) / mean(vals) > effect_tolerance:
            blockers.append("EFFECT_INSTABILITY")
    return ScientificVerdict(
        "RECOMMEND_FURTHER_SHADOW_ONLY" if not blockers and not missing else "RESEARCH_BLOCKED",
        missing,
        tuple(blockers),
    )


def reputation(lake: Lake) -> dict[str, tuple[int, float]]:
    """Predeclared prediction Brier scores with shrinkage toward neutral 0.25."""
    resolved = {r.body["subject"]: r for r in lake.records(kind="RESEARCH")}
    scores: dict[str, list[float]] = {}
    for r in lake.records(kind="FORECAST"):
        p = r.body["payload"]
        result = resolved.get(r.body["subject"])
        if not result or result.seq <= r.seq:
            continue
        outcome = result.body["payload"]
        if outcome.get("criterion_hash") != p["criterion_hash"]:
            continue
        success = outcome.get("success")
        if not isinstance(success, bool):
            continue
        score = (float(p["probability"]) - int(success)) ** 2
        scores.setdefault(str(p["researcher"]), []).append(score)
    return {
        role: (len(vals), (sum(vals) + 5 * 0.25) / (len(vals) + 5)) for role, vals in scores.items()
    }


@dataclass(frozen=True, slots=True)
class Experiment:
    experiment_id: str
    family: str
    researcher: str
    expected_information: float
    estimated_dollars: float
    falsification_value: float


def allocate_compute(
    experiments: tuple[Experiment, ...],
    dollars: float,
    calibration: dict[str, tuple[int, float]],
    *,
    family_cap: float,
) -> tuple[Experiment, ...]:
    if not math.isfinite(dollars + family_cap) or min(dollars, family_cap) < 0:
        raise ValueError("invalid compute budget")
    if len({e.experiment_id for e in experiments}) != len(experiments):
        raise ValueError("duplicate experiment ID")
    ranked = []
    for e in experiments:
        if (
            not all(
                math.isfinite(v)
                for v in (e.expected_information, e.estimated_dollars, e.falsification_value)
            )
            or not 0 <= e.expected_information <= 1
            or not 0 <= e.falsification_value <= 1
            or e.estimated_dollars <= 0
        ):
            raise ValueError("invalid research economics")
        _, brier = calibration.get(e.researcher, (0, 0.25))
        if not 0 <= brier <= 1:
            raise ValueError("calibration must be a Brier score")
        value = (e.expected_information + e.falsification_value) * (1 - brier)
        ranked.append((value / e.estimated_dollars, e))
    use: dict[str, float] = {}
    chosen = []
    remaining = dollars
    for score, e in sorted(ranked, key=lambda x: (-x[0], x[1].experiment_id)):
        if score <= 0 or e.estimated_dollars > remaining:
            continue
        if use.get(e.family, 0) + e.estimated_dollars > family_cap:
            continue
        chosen.append(e)
        use[e.family] = use.get(e.family, 0) + e.estimated_dollars
        remaining -= e.estimated_dollars
    return tuple(chosen)
