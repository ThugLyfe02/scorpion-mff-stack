"""Offline research impact accounting; never grants operational authority."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .basilisk_compound import Artifact, invalidation_closure


@dataclass(frozen=True, slots=True)
class Impact:
    root: str
    affected: tuple[str, ...]
    downstream_value: int


def measure_impact(
    artifacts: tuple[Artifact, ...], roots: tuple[str, ...],
    values: dict[str, int],
) -> tuple[Impact, ...]:
    """Measure declared downstream value, counting shared descendants once per root."""
    if len(roots) > 128 or len(set(roots)) != len(roots):
        raise ValueError("root roster")
    if set(values) != {a.identity for a in artifacts}:
        raise ValueError("value roster mismatch")
    if any(type(v) is not int or not 0 <= v <= 10**12 for v in values.values()):
        raise ValueError("value range")
    invalidation_closure(artifacts, frozenset(roots))
    result = []
    for root in sorted(roots):
        affected = invalidation_closure(artifacts, frozenset({root}))
        result.append(Impact(
            root, affected, sum(values[k] for k in affected if k != root),
        ))
    return tuple(result)


def computation_key(
    *, implementation: str, dataset: str, parameters: str,
    environment: str, upstream: tuple[str, ...],
) -> str:
    """Hash exact declared input identities; does not attest their authenticity.

    Upstream order is significant. Parameters must already be canonicalized by
    the caller. Cache reuse additionally requires verified output and entitlement.
    """
    if len(upstream) > 256:
        raise ValueError("upstream bound")
    fields = (implementation, dataset, parameters, environment, *upstream)
    for field in fields:
        if (
            not isinstance(field, str) or len(field) != 64
            or any(c not in "0123456789abcdef" for c in field)
        ):
            raise ValueError("expected lowercase sha256 identity")
    payload = json.dumps(
        ["scorpion.basilisk.computation.v1", *fields], separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()
