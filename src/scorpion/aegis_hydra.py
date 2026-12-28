"""Hydra: compare frozen validator revisions on committed challenge rosters.

The evaluator consumes externally produced predictions, not executable agent code.
Separate challenge custody and trustworthy timestamps remain operational requirements.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _pin
from .aegis_science import _aware, _digest
from .execution_meta_labels import _fields, _stamp, _text
from .provenance import canonical_json, stable_hash


@dataclass(frozen=True, slots=True)
class Challenge:
    identity: str
    family: str
    commitment: str


@dataclass(frozen=True, slots=True)
class Answer:
    identity: str
    nonce: str
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Submission:
    revision: str
    identity: str
    findings: tuple[str, ...]
    submitted: datetime


@dataclass(frozen=True, slots=True)
class ValidatorScore:
    revision: str
    cases: int
    exact: int
    missed_findings: int
    unexpected_findings: int
    missing_cases: int
    clean_cases: int
    clean_false_alarms: int
    families_failed: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HydraReport:
    roster_sha256: str
    scores: tuple[ValidatorScore, ...]
    incumbent: str
    review_candidates: tuple[str, ...]
    report_sha256: str
    authority: str = "SYNTHETIC_RESEARCH_ONLY"
    verifies_holdout_secrecy: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def answer_commitment(answer: Answer) -> str:
    _digest(answer.nonce)
    return hashlib.sha256(
        b"scorpion.hydra-answer.v1\x00"+canonical_json(answer).encode()
    ).hexdigest()


def _findings(values: tuple[str, ...]) -> None:
    if len(values) > 64 or tuple(sorted(set(values))) != values:
        raise ValueError("hydra findings must be canonical")
    if any(not v or len(v) > 128 for v in values):
        raise ValueError("hydra finding bound")


def evaluate_hydra(
    challenges: tuple[Challenge, ...], answers: tuple[Answer, ...],
    submissions: tuple[Submission, ...], *, revisions: tuple[str, ...],
    incumbent: str, development_ids: tuple[str, ...], frozen: datetime,
    deadline: datetime, revealed: datetime, as_of: datetime,
) -> HydraReport:
    if not all(_aware(t) for t in (frozen, deadline, revealed, as_of)):
        raise ValueError("hydra clock")
    if not frozen < deadline < revealed <= as_of:
        raise ValueError("hydra chronology")
    if not 1 <= len(challenges) <= 4096 or not 2 <= len(revisions) <= 64:
        raise ValueError("hydra roster bound")
    if len(set(revisions)) != len(revisions) or incumbent not in revisions:
        raise ValueError("hydra revision roster")
    for revision in revisions:
        _digest(revision)
    if len(development_ids) > 65536:
        raise ValueError("hydra development roster bound")
    for identity in development_ids:
        _digest(identity)
    roster = {c.identity: c for c in challenges}
    if len(roster) != len(challenges) or set(roster).intersection(development_ids):
        raise ValueError("hydra duplicate or development challenge")
    for c in challenges:
        _digest(c.identity)
        _digest(c.commitment)
        if not c.family or len(c.family) > 128:
            raise ValueError("hydra family")
    truth = {a.identity: a for a in answers}
    if len(answers) != len(truth) or set(truth) != set(roster):
        raise ValueError("hydra incomplete oracle")
    for a in answers:
        _findings(a.findings)
        if answer_commitment(a) != roster[a.identity].commitment:
            raise ValueError("hydra oracle commitment mismatch")
    if not any(a.findings for a in answers) or not any(not a.findings for a in answers):
        raise ValueError("hydra needs clean and defective controls")
    if len(submissions) > len(roster)*len(revisions):
        raise ValueError("hydra submission bound")
    predictions: dict[tuple[str, str], tuple[str, ...]] = {}
    for s in submissions:
        _findings(s.findings)
        key = (s.revision, s.identity)
        if (
            s.revision not in revisions or s.identity not in roster or key in predictions
            or not _aware(s.submitted) or not frozen <= s.submitted <= deadline
        ):
            raise ValueError("hydra submission integrity")
        predictions[key] = s.findings
    scores = []
    for revision in sorted(revisions):
        exact = missed = unexpected = missing = clean = false_alarms = 0
        failed: set[str] = set()
        for identity, c in roster.items():
            expected = set(truth[identity].findings)
            clean += int(not expected)
            prediction = predictions.get((revision, identity))
            if prediction is None:
                missing += 1
                failed.add(c.family)
                continue
            actual = set(prediction)
            missed += len(expected-actual)
            unexpected += len(actual-expected)
            false_alarms += int(not expected and bool(actual))
            exact += int(expected == actual)
            if expected != actual:
                failed.add(c.family)
        scores.append(ValidatorScore(
            revision, len(roster), exact, missed, unexpected, missing, clean,
            false_alarms, tuple(sorted(failed)),
        ))
    baseline = next(s for s in scores if s.revision == incumbent)
    # Strict improvement and zero known errors, never automatic replacement.
    candidates = tuple(s.revision for s in scores if s.revision != incumbent
                       and s.exact > baseline.exact and s.exact == s.cases)
    root = stable_hash((tuple(sorted(challenges, key=lambda c: c.identity)),
                        tuple(sorted(revisions)), tuple(sorted(development_ids)),
                        frozen, deadline))
    material = (root, tuple(scores), incumbent, candidates)
    return HydraReport(*material, stable_hash(("hydra-v1", material, revealed, as_of,
                        tuple(sorted(submissions, key=lambda s: (s.revision, s.identity))))))


def load_hydra(path: Path, pin: str, *, as_of: datetime) -> HydraReport:
    d = _pin(path, pin, 32 << 20)
    _fields(d, {"schema", "authority", "challenges", "answers", "submissions",
                "revisions", "incumbent", "development_ids", "frozen", "deadline", "revealed"})
    if d["schema"] != "scorpion.hydra.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("hydra authority")
    for name, bound in (("challenges", 4096), ("answers", 4096),
                        ("submissions", 262144), ("revisions", 64),
                        ("development_ids", 65536)):
        if not isinstance(d[name], list) or len(d[name]) > bound:
            raise ValueError("hydra input bound")
    challenges = []
    for row in d["challenges"]:
        _fields(row, {"identity", "family", "commitment"})
        challenges.append(Challenge(_text(row["identity"]), _text(row["family"]),
                                    _text(row["commitment"])))
    answers = []
    for row in d["answers"]:
        _fields(row, {"identity", "nonce", "findings"})
        if not isinstance(row["findings"], list) or len(row["findings"]) > 64:
            raise ValueError("hydra answer findings")
        answers.append(Answer(_text(row["identity"]), _text(row["nonce"]),
                              tuple(_text(v) for v in row["findings"])))
    submissions = []
    for row in d["submissions"]:
        _fields(row, {"revision", "identity", "findings", "submitted"})
        if not isinstance(row["findings"], list) or len(row["findings"]) > 64:
            raise ValueError("hydra submission findings")
        submissions.append(Submission(
            _text(row["revision"]), _text(row["identity"]),
            tuple(_text(v) for v in row["findings"]), _stamp(row["submitted"]),
        ))
    return evaluate_hydra(
        tuple(challenges), tuple(answers), tuple(submissions),
        revisions=tuple(_text(v) for v in d["revisions"]),
        incumbent=_text(d["incumbent"]),
        development_ids=tuple(_text(v) for v in d["development_ids"]),
        frozen=_stamp(d["frozen"]), deadline=_stamp(d["deadline"]),
        revealed=_stamp(d["revealed"]), as_of=as_of,
    )
