"""Offline revision surveillance over complete native paper activity archives.

A later agreeing snapshot can reveal a late fee, correction or disappeared row.
It cannot prove provider finality or silently amend a signed economic result.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path
from typing import Any

from .delivery import paper_money
from .execution_meta_labels import _text, _unique_json
from .paper_evidence_collector import _private_write
from .paper_raw_evidence import (
    RawAccountReceipt,
    pinned_bytes,
    replay_account_activity_artifact,
    replay_activity_revision_artifact,
)
from .paper_venue import _uuid
from .provenance import canonical_json, stable_hash


@dataclass(frozen=True, slots=True)
class ActivityRevision:
    activity_id: str
    change: str
    previous_row_sha256: str | None
    current_row_sha256: str | None
    previous_activity_type: str | None
    current_activity_type: str | None
    observed_fee_net_change_usd: Decimal | None


@dataclass(frozen=True, slots=True)
class AccountActivityRevisionReport:
    schema: str
    status: str
    account_ref: str
    session_date: date
    previous_source_sha256: str
    current_source_sha256: str
    previous_cutoff: datetime
    current_cutoff: datetime
    previous_observed_at: datetime
    current_observed_at: datetime
    as_of: datetime
    previous_activity_count: int
    current_activity_count: int
    revisions: tuple[ActivityRevision, ...]
    blockers: tuple[str, ...]
    requires_closeout_re_review: bool
    authority: str = "RESEARCH_ONLY"
    certifies_provider_finality: bool = False
    certifies_session_fee_allocation: bool = False
    modifies_prior_evidence: bool = False
    clears_prior_review_requirements: bool = False
    authorizes_training: bool = False
    authorizes_orders: bool = False


def _source(
    path: Path, pin: str, *, account: str, day: date,
) -> tuple[RawAccountReceipt, tuple[dict[str, Any], ...]]:
    data = _unique_json(pinned_bytes(path, pin))
    kind = data.get("kind")
    if kind == "activities":
        return replay_account_activity_artifact(path, pin, account=account, day=day)
    if kind == "activity_revision":
        return replay_activity_revision_artifact(path, pin, account=account, day=day)
    raise ValueError("activity revision requires a complete activity archive")


def _fee(row: dict[str, Any] | None) -> Decimal | None:
    if row is None:
        return Decimal(0)
    if row.get("activity_type") != "FEE" or row.get("currency") not in (None, "USD"):
        return None
    try:
        value = _text(row.get("net_amount"))
        sign = -1 if value.startswith("-") else 1
        return sign * paper_money(value[1:] if sign < 0 else value)
    except ValueError:
        # Preserve malformed/unsupported evidence as a visible change, never
        # manufacture an amount for it or discard the underlying row hash.
        return None


def compare_account_activity(
    *, previous: Path, previous_pin: str, current: Path, current_pin: str,
    account_id: str, session_date: date, as_of: datetime,
) -> AccountActivityRevisionReport:
    account = _uuid(account_id)
    if (
        as_of.tzinfo is None or as_of.utcoffset() is None or as_of > datetime.now(UTC)
        or previous_pin == current_pin
    ):
        raise ValueError("activity revision observation time or distinct source identity")
    before, old = _source(previous, previous_pin, account=account, day=session_date)
    after, new = _source(current, current_pin, account=account, day=session_date)
    if (
        after.kind != "activity_revision" or before.cutoff > after.cutoff
        or not before.completed_at < after.started_at <= after.completed_at <= as_of
    ):
        raise ValueError("activity revision recapture must follow original observation")
    old_by_id = {_text(row.get("id")): row for row in old}
    new_by_id = {_text(row.get("id")): row for row in new}
    revisions: list[ActivityRevision] = []
    blockers: set[str] = set()
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        for identity in sorted(old_by_id.keys() | new_by_id.keys()):
            prior, latest = old_by_id.get(identity), new_by_id.get(identity)
            if canonical_json(prior) == canonical_json(latest):
                continue
            old_type = _text(prior.get("activity_type")) if prior is not None else None
            new_type = _text(latest.get("activity_type")) if latest is not None else None
            change = "ADDED" if prior is None else "REMOVED" if latest is None else "CHANGED"
            old_fee, new_fee = _fee(prior), _fee(latest)
            fee_delta = (new_fee - old_fee if old_fee is not None and new_fee is not None
                         else None)
            revisions.append(ActivityRevision(
                identity, change, stable_hash(prior) if prior is not None else None,
                stable_hash(latest) if latest is not None else None,
                old_type, new_type, fee_delta,
            ))
            if change == "REMOVED":
                blockers.add("previously_observed_activity_removed")
            if change == "CHANGED":
                blockers.add("previously_observed_activity_revised")
            if any(value not in (None, "FILL", "FEE") for value in (old_type, new_type)):
                blockers.add("unmodeled_activity_type_requires_review")
    if revisions:
        blockers.add("account_activity_changed_since_prior_capture")
    return AccountActivityRevisionReport(
        "scorpion.paper-account-activity-revision.v1",
        "REVIEW_REQUIRED" if revisions else "NO_CHANGE_OBSERVED",
        account, session_date, previous_pin, current_pin, before.cutoff, after.cutoff,
        before.completed_at, after.completed_at, as_of, len(old), len(new), tuple(revisions),
        tuple(sorted(blockers)), bool(revisions),
    )


def prepare_account_activity_revision(
    *, previous: Path, previous_pin: str, current: Path, current_pin: str,
    account_id: str, session_date: date, as_of: datetime, output: Path,
) -> AccountActivityRevisionReport:
    report = compare_account_activity(
        previous=previous, previous_pin=previous_pin, current=current, current_pin=current_pin,
        account_id=account_id, session_date=session_date, as_of=as_of,
    )
    _private_write(output, canonical_json(report).encode())
    return report
