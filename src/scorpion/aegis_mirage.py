"""Mirage: deterministic synthetic validator challenge fixtures.

The oracle is retained separately from the validator's input. This is a
regression harness, not a blind external validator certification.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from .aegis_science import Claim, Evidence, chronos
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class ChallengeResult:
    name: str
    expected: tuple[str, ...]
    detected: tuple[str, ...]
    missed: tuple[str, ...]
    unexpected: tuple[str, ...]
    antibody_sha256: str


@dataclass(frozen=True, slots=True)
class MirageReport:
    cases: tuple[ChallengeResult, ...]
    passed: bool
    missed_findings: int
    unexpected_findings: int
    report_sha256: str
    authority: str = "SYNTHETIC_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def run_mirage(
    validator: Callable[[Claim, datetime], tuple[str, ...]] | None = None,
) -> MirageReport:
    def default(claim: Claim, now: datetime) -> tuple[str, ...]:
        return chronos(claim, as_of=now)

    validate = validator or default
    now = datetime(2026, 11, 24, 15, tzinfo=UTC)
    item = Evidence("a"*64, "SIMULATED", now-timedelta(minutes=3),
                    now-timedelta(minutes=2), now-timedelta(minutes=1),
                    now+timedelta(days=1))
    claim = Claim("fixture", "DISCOVERY", "b"*64, "synthetic", now,
                  now+timedelta(hours=1), ("bounded fixture",), ("contradiction",),
                  (item,), ())
    future = replace(item, received=now+timedelta(microseconds=1))
    expired = replace(item, expires=now)
    fake = replace(item, kind="INDEPENDENTLY_VALIDATED")
    fixtures = (
        ("clean", claim, ()),
        ("future_receipt", replace(claim, supporting=(future,)), ("TEMPORAL_LEAKAGE",)),
        ("expired", replace(claim, supporting=(expired,)),
         ("EXPIRED_AT_DECISION", "STALE_AT_REVIEW")),
        ("double_count", replace(claim, contradicting=(item,)),
         ("DUPLICATED_OR_CONFLICTING_EVIDENCE",)),
        ("fake_validation", replace(claim, supporting=(fake,)),
         ("VALIDATION_LABEL_UNSUBSTANTIATED",)),
        ("unsupported", replace(claim, supporting=()), ("NO_SUPPORTING_EVIDENCE",)),
    )
    cases = []
    for name, candidate, expected in fixtures:
        detected = tuple(sorted(set(validate(candidate, now))))
        missed = tuple(sorted(set(expected)-set(detected)))
        unexpected = tuple(sorted(set(detected)-set(expected)))
        cases.append(ChallengeResult(
            name, expected, detected, missed, unexpected,
            stable_hash(("antibody-v1", candidate, expected)),
        ))
    rows = tuple(cases)
    miss = sum(len(v.missed) for v in rows)
    extra = sum(len(v.unexpected) for v in rows)
    return MirageReport(rows, not (miss or extra), miss, extra,
                        stable_hash(("mirage-v1", rows)))
