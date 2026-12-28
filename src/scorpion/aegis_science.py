"""Babel/Chronos: immutable research claims and deterministic temporal checks.

Declared clocks are not independently authenticated clocks. No execution authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from .provenance import stable_hash

ROLES = frozenset({"DISCOVERY", "PROSECUTION", "REPLICATION", "RISK", "VALIDATOR_AUDIT"})
KINDS = frozenset({"OBSERVED", "SIMULATED", "INFERRED", "INDEPENDENTLY_VALIDATED"})
_DOMAIN = "scorpion.scientific-claim.v1"


def _digest(value: str) -> None:
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("scientific evidence digest")


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True, slots=True)
class Evidence:
    identity: str
    kind: str
    event: datetime
    published: datetime
    received: datetime
    expires: datetime

    def __post_init__(self) -> None:
        _digest(self.identity)
        if self.kind not in KINDS or not all(
            _aware(t) for t in (self.event, self.published, self.received, self.expires)
        ):
            raise ValueError("scientific evidence scope or clock")


@dataclass(frozen=True, slots=True)
class Claim:
    agent: str
    role: str
    hypothesis: str
    family: str
    made_at: datetime
    horizon: datetime
    assumptions: tuple[str, ...]
    invalidators: tuple[str, ...]
    supporting: tuple[Evidence, ...]
    contradicting: tuple[Evidence, ...]

    def __post_init__(self) -> None:
        _digest(self.hypothesis)
        if self.role not in ROLES or not self.agent or not self.family:
            raise ValueError("scientific claim identity")
        if not _aware(self.made_at) or not _aware(self.horizon):
            raise ValueError("scientific claim clock")
        if not self.made_at < self.horizon or not self.assumptions or not self.invalidators:
            raise ValueError("scientific claim must be falsifiable")
        if len(self.supporting)+len(self.contradicting) > 256:
            raise ValueError("scientific evidence roster bound")
        if any(len(v) > 512 or not v.strip() for v in (
            self.agent, self.family, *self.assumptions, *self.invalidators,
        )):
            raise ValueError("scientific claim text bound")
        if len(self.assumptions)+len(self.invalidators) > 64:
            raise ValueError("scientific assumption roster bound")

    @property
    def digest(self) -> str:
        return stable_hash((_DOMAIN, self))


def chronos(claim: Claim, *, as_of: datetime) -> tuple[str, ...]:
    if not _aware(as_of) or as_of > datetime.now(UTC):
        raise ValueError("scientific evaluation clock")
    findings: set[str] = set()
    if claim.made_at > as_of:
        findings.add("FUTURE_CLAIM")
    if not claim.supporting:
        findings.add("NO_SUPPORTING_EVIDENCE")
    all_evidence = claim.supporting+claim.contradicting
    if len({v.identity for v in all_evidence}) != len(all_evidence):
        findings.add("DUPLICATED_OR_CONFLICTING_EVIDENCE")
    for item in all_evidence:
        if not item.event <= item.published <= item.received <= claim.made_at:
            findings.add("TEMPORAL_LEAKAGE")
        if item.expires <= claim.made_at:
            findings.add("EXPIRED_AT_DECISION")
        if item.expires <= as_of:
            findings.add("STALE_AT_REVIEW")
        if item.kind == "INDEPENDENTLY_VALIDATED":
            # A label is not a signature or a verified original source.
            findings.add("VALIDATION_LABEL_UNSUBSTANTIATED")
    return tuple(sorted(findings))


@dataclass(frozen=True, slots=True)
class TribunalReport:
    hypothesis: str
    claims: tuple[str, ...]
    findings: tuple[tuple[str, tuple[str, ...]], ...]
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    verifies_agent_independence: bool = False
    verifies_evidence_authenticity: bool = False


def tribunal(claims: tuple[Claim, ...], *, as_of: datetime) -> TribunalReport:
    if not 1 <= len(claims) <= 64:
        raise ValueError("tribunal claim roster")
    if len({(c.hypothesis, c.family) for c in claims}) != 1:
        raise ValueError("tribunal hypothesis scope")
    blockers = {"INDEPENDENT_SOURCE_AND_ROLE_REVIEW_REQUIRED"}
    if len({c.digest for c in claims}) != len(claims):
        blockers.add("DUPLICATE_CLAIM")
    if len({c.agent for c in claims}) != len(claims):
        blockers.add("ROLE_COLLISION")
    if {c.role for c in claims} != ROLES:
        blockers.add("MISSING_ADVERSARIAL_ROLE")
    ordered = sorted(claims, key=lambda c: c.digest)
    findings = tuple((c.digest, chronos(c, as_of=as_of)) for c in ordered)
    if any(v for _, v in findings):
        blockers.add("CLAIM_INTEGRITY_FINDINGS")
    if any(c.contradicting for c in claims):
        blockers.add("CONTRADICTION_REQUIRES_REVIEW")
    material = (claims[0].hypothesis, tuple(c.digest for c in ordered), findings,
                tuple(sorted(blockers)), "REVIEW_REQUIRED")
    return TribunalReport(*material, stable_hash(("tribunal-v1", as_of, material)))
