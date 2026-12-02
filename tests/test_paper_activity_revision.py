"""Late-posting and revision cases use injected GET-only synthetic transports."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from urllib.parse import urlsplit

import pytest
from test_paper_equity import CLOSE, DAY, OPEN
from test_paper_evidence_automation import (
    ACCOUNT,
    DAY_DATE,
    campaign,
    pin,
    transport_for,
)

from scorpion.paper_account_closeout import prepare_round_trip_draft
from scorpion.paper_activity_revision import (
    compare_account_activity,
    prepare_account_activity_revision,
)
from scorpion.paper_evidence_collector import collect_venue_artifact
from scorpion.paper_raw_evidence import (
    collect_account_activity_artifact,
    collect_activity_revision_artifact,
)

assert campaign  # shared original-source fixture, not precomputed report input


def recapture(c, *, suffix="revision", later=None):
    when = later or (CLOSE+timedelta(days=1))
    path = c.tmp / f"{suffix}.json"
    receipt = collect_activity_revision_artifact(
        account_id=ACCOUNT, session_date=DAY_DATE, cutoff=when, output=path,
        transport=transport_for(c.remote), clock=lambda: when+timedelta(seconds=1),
    )
    return path, receipt


def compare(c, path, *, previous=None, previous_pin=None):
    return compare_account_activity(
        previous=previous or c.inputs.activity_source,
        previous_pin=previous_pin or c.inputs.activity_pin,
        current=path, current_pin=pin(path), account_id=ACCOUNT, session_date=DAY_DATE,
        as_of=CLOSE+timedelta(days=3),
    )


def test_late_fee_recapture_identifies_changed_economic_evidence(campaign):
    c = campaign
    old_bytes = c.inputs.activity_source.read_bytes()
    c.remote["activities"].append({
        "id": "late-fee", "activity_type": "FEE", "date": (DAY_DATE+timedelta(days=1)).isoformat(),
        "net_amount": "-0.01357924", "currency": "USD",
    })
    path, receipt = recapture(c)
    with localcontext() as ctx:
        ctx.prec = 6
        report = compare(c, path)
    assert receipt.kind == "activity_revision"
    assert report.status == "REVIEW_REQUIRED" and report.requires_closeout_re_review
    assert len(report.revisions) == 1
    change = report.revisions[0]
    assert change.change == "ADDED" and change.activity_id == "late-fee"
    assert change.observed_fee_net_change_usd == Decimal("-0.01357924")
    assert not report.certifies_session_fee_allocation
    assert not report.certifies_provider_finality and not report.authorizes_orders
    assert c.inputs.activity_source.read_bytes() == old_bytes


def test_same_native_rows_after_later_capture_do_not_certify_finality(campaign):
    c = campaign
    c.remote["activities"].reverse()
    path, _ = recapture(c)
    output = c.tmp / "comparison.json"
    report = prepare_account_activity_revision(
        previous=c.inputs.activity_source, previous_pin=c.inputs.activity_pin,
        current=path, current_pin=pin(path), account_id=ACCOUNT, session_date=DAY_DATE,
        as_of=CLOSE+timedelta(days=2), output=output,
    )
    assert report.status == "NO_CHANGE_OBSERVED"
    assert not report.revisions and not report.blockers and not report.requires_closeout_re_review
    assert not report.certifies_provider_finality
    assert output.stat().st_mode & 0o077 == 0
    assert json.loads(output.read_bytes())["current_source_sha256"] == pin(path)


def test_changed_and_deleted_activity_rows_remain_visible(campaign):
    c = campaign
    c.remote["activities"].pop(0)
    c.remote["activities"][-1]["net_amount"] = "-0.23"
    path, _ = recapture(c)
    report = compare(c, path)
    assert {row.change for row in report.revisions} == {"REMOVED", "CHANGED"}
    fee = next(row for row in report.revisions if row.activity_id == "fee1")
    assert fee.observed_fee_net_change_usd == Decimal("-0.03")
    assert fee.previous_row_sha256 != fee.current_row_sha256
    assert "previously_observed_activity_removed" in report.blockers
    assert "previously_observed_activity_revised" in report.blockers


@pytest.mark.parametrize("kind,amount", [("CORR", "0"), ("FEE", "NaN"), ("FEE", None)])
def test_unsupported_or_malformed_revision_does_not_acquire_a_dollar_value(campaign, kind, amount):
    c = campaign
    c.remote["activities"].append({"id": "unsupported", "activity_type": kind,
                                    "date": DAY, "net_amount": amount})
    path, _ = recapture(c)
    report = compare(c, path)
    assert report.status == "REVIEW_REQUIRED"
    assert report.revisions[0].observed_fee_net_change_usd is None
    assert not report.authorizes_training


def test_all_activity_passes_bind_native_account_before_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "fixture")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "fixture")
    calls = []

    def wrong(req, timeout):
        calls.append(urlsplit(req.full_url).path)
        return 200, json.dumps({"id": "00000000-0000-0000-0000-000000000099",
                               "currency": "USD"}).encode()

    with pytest.raises(ValueError, match="identity mismatch"):
        collect_account_activity_artifact(account_id=ACCOUNT, session_date=DAY_DATE,
                                          cutoff=CLOSE, output=tmp_path / "wrong.json",
                                          transport=wrong, clock=lambda: CLOSE)
    assert calls == ["/v2/account"] and not (tmp_path / "wrong.json").exists()


def test_later_capture_is_bounded_and_future_asof_is_refused(campaign):
    c = campaign

    def forbidden(*args):
        raise AssertionError("must reject before network")

    with pytest.raises(ValueError, match="seven days"):
        collect_activity_revision_artifact(
            account_id=ACCOUNT, session_date=DAY_DATE, cutoff=CLOSE+timedelta(days=8),
            output=c.tmp / "too-late.json", transport=forbidden,
            clock=lambda: CLOSE+timedelta(days=8),
        )
    path, _ = recapture(c)
    with pytest.raises(ValueError, match="recapture must follow"):
        compare_account_activity(
            previous=path, previous_pin=pin(path), current=c.inputs.activity_source,
            current_pin=c.inputs.activity_pin, account_id=ACCOUNT, session_date=DAY_DATE,
            as_of=CLOSE+timedelta(days=3),
        )
    with pytest.raises(ValueError, match="pin mismatch"):
        compare(c, path, previous_pin="0"*64)
    with pytest.raises(ValueError, match="observation time"):
        compare_account_activity(
            previous=c.inputs.activity_source, previous_pin=c.inputs.activity_pin,
            current=path, current_pin=pin(path), account_id=ACCOUNT, session_date=DAY_DATE,
            as_of=datetime.now(UTC)+timedelta(days=1),
        )


def test_existing_preopen_collector_remains_compatible_with_full_closeout(campaign):
    c = campaign
    old_style = c.tmp / "pr17-opening.json"
    collect_venue_artifact(account_id=ACCOUNT, session_date=DAY_DATE, opening=True,
                           output=old_style, transport=transport_for({
                               "cash": "10000", "orders": [], "fills": [],
                           }), clock=lambda: OPEN-timedelta(seconds=2))
    inputs = replace(c.inputs, opening_source=old_style, opening_pin=pin(old_style))
    receipt = prepare_round_trip_draft(inputs, collected=c.collected,
                                       source_output=c.tmp / "compat-source.json",
                                       output=c.tmp / "compat-closeout.json")
    assert receipt.reconstructed_cash_change_usd == Decimal("2.80")
    assert not receipt.certifies_provider_fee_finality


def test_revision_cli_requires_explicit_collection_authorization():
    import argparse

    from scorpion.paper_evidence_cli import register_evidence_commands

    parser = argparse.ArgumentParser()
    register_evidence_commands(parser.add_subparsers(dest="command", required=True))
    with pytest.raises(SystemExit):
        parser.parse_args(["paper-collect-activity-revision", "--account-id", ACCOUNT,
                           "--session-date", DAY, "--cutoff", CLOSE.isoformat(),
                           "--out", "uncreated.json"])


def test_subsequent_no_change_does_not_clear_prior_revision_finding(campaign):
    c = campaign
    c.remote["activities"][-1]["net_amount"] = "-0.22"
    first, _ = recapture(c, suffix="first")
    assert compare(c, first).requires_closeout_re_review
    second, _ = recapture(c, suffix="second", later=CLOSE+timedelta(days=2))
    report = compare(c, second, previous=first, previous_pin=pin(first))
    assert report.status == "NO_CHANGE_OBSERVED" and not report.revisions
    assert not report.clears_prior_review_requirements
