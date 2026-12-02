"""Synthetic raw source and complete-account closeout tests; no network calls."""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_paper_equity import CLOSE, DAY, OPEN, RULES, SCHEDULE, fixture, ns

from scorpion.causal_features import load_paper_intent_features
from scorpion.delivery import PaperAccountSnapshot, PaperDeliveryLedger, PaperOrderRequest
from scorpion.paper_account_closeout import (
    RoundTripDraftInputs,
    prepare_round_trip_draft,
    verify_round_trip_draft,
)
from scorpion.paper_cost_draft import prepare_cost_draft, verify_cost_draft
from scorpion.paper_evidence_collector import collect_venue_artifact, prepare_outcome_draft
from scorpion.paper_raw_evidence import (
    collect_account_activity_artifact,
    collect_opening_artifact,
    parse_fee_statement,
    parse_market_receipts,
    prepare_cost_source,
    replay_account_activity_artifact,
    replay_opening_artifact,
)
from scorpion.paper_venue import _order, load_paper_risk_policy
from scorpion.provenance import canonical_json, stable_hash
from scorpion.session_service import Journal, read_verified_paper_records

ACCOUNT = "00000000-0000-0000-0000-000000000001"
BUY = "00000000-0000-0000-0000-000000000002"
SELL = "00000000-0000-0000-0000-000000000003"
DAY_DATE = date.fromisoformat(DAY)
HEADER = ("account_ref", "session_date", "venue_order_id", "currency", "fees_usd", "rebates_usd")


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(canonical_json(value))
    return path


def write_fees(path, *, buy="0.10", sell="0.15", rebate="0.05", omit=False):
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerow((ACCOUNT, DAY, BUY, "USD", buy, "0"))
        if not omit:
            writer.writerow((ACCOUNT, DAY, SELL, "USD", sell, rebate))
    return path


def raw_order(req, policy, identity, *, state, filled, average, terminal):
    return {
        "id": identity, "client_order_id": req.client_id(policy), "asset_class": "us_equity",
        "type": "limit", "time_in_force": "day", "extended_hours": False,
        "symbol": "XYZ", "side": req.side, "qty": str(req.quantity),
        "limit_price": str(req.limit), "filled_qty": str(filled), "filled_avg_price": average,
        "status": state, "submitted_at": req.created.isoformat(), "updated_at": terminal.isoformat(),
        "filled_at" if state == "filled" else "canceled_at": terminal.isoformat(),
    }


def raw_fill(identity, order, qty, total, price, when, side):
    return {
        "activity_type": "FILL", "id": identity, "order_id": order, "qty": str(qty),
        "cum_qty": str(qty), "leaves_qty": str(total-qty), "price": price,
        "symbol": "XYZ", "side": side, "type": "fill" if qty == total else "partial_fill",
        "transaction_time": when.isoformat(),
    }


def transport_for(remote):
    def transport(req, timeout):
        assert req.method == "GET" and timeout == 3
        assert urlsplit(req.full_url).netloc == "paper-api.alpaca.markets"
        url = urlsplit(req.full_url)
        params = parse_qs(url.query)
        if url.path == "/v2/account":
            body = {"id": ACCOUNT, "currency": "USD", "status": "ACTIVE",
                    "cash": remote["cash"], "buying_power": remote["cash"],
                    "trading_blocked": False, "account_blocked": False}
        elif url.path == "/v2/orders":
            body = remote["orders"] if params["status"] == ["all"] else []
        elif url.path == "/v2/positions":
            body = []
        elif url.path == "/v2/account/activities":
            body = (remote["fills"] if params.get("activity_types") == ["FILL"]
                    else remote["activities"])
        else:
            raise AssertionError(req.full_url)
        return 200, json.dumps(body).encode()
    return transport


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    from scorpion.execution_meta_labels import PaperOutcomeAdmission

    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "synthetic-fixture-key")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "synthetic-fixture-secret")
    original = fixture(tmp_path / "initial-fixture.jsonl")
    _, source_records = read_verified_paper_records(original)
    journal = tmp_path / "session.jsonl"
    source_writer = Journal(journal)
    for source_row in source_records:
        source_row = dict(source_row)
        source_row.pop("seq")
        if source_row["kind"] == "session_end":
            source_row["feed_messages"] = 100
        source_writer.submit(source_row)
    source_writer.close()
    evidence = load_paper_intent_features(journal)
    _, records = read_verified_paper_records(journal)
    initial, chase = evidence.rows
    exit_row = next(row for row in records if row["kind"] == "conditional_exit_intent")
    risk = write_json(tmp_path / "risk.json", {
        "schema": "scorpion.paper-risk.v1", "authority": "PAPER_ONLY", "account_id": ACCOUNT,
        "session_date": DAY, "maximum_order_usd": "100", "maximum_session_buy_usd": "500",
        "maximum_symbol_buy_usd": "500", "maximum_group_buy_usd": "500",
        "fee_cash_buffer_usd": "5", "maximum_working_orders": 4,
        "symbols_and_groups": {"XYZ": "fixture"},
    })
    policy = load_paper_risk_policy(risk, pin(risk))
    ledger = PaperDeliveryLedger(tmp_path / "paper.db", policy)

    def snapshot(at, cash="10000", orders=(), positions=()):
        return PaperAccountSnapshot(ACCOUNT, at, Decimal(cash), Decimal(cash), tuple(orders),
                                    tuple(positions), "e"*64, False)

    opening_time = OPEN-timedelta(seconds=2)
    opening_head = ledger.initialize(snapshot(opening_time), now=opening_time).chain_sha256
    worker = write_json(tmp_path / "worker.json", {
        "schema": "scorpion.supervised-paper-worker.v1", "authority": "PAPER_ONLY",
        "risk_sha256": pin(risk), "opening_ledger_head": opening_head, "exit_limits": {"XYZ": "10"},
    })
    lines = journal.read_bytes().splitlines(keepends=True)
    entry_row = records[initial.intent_seq-1]
    req = PaperOrderRequest(
        "a", "INITIAL", "XYZ", 10, Decimal("10.00"),
        stable_hash((records[initial.decision_seq-1], entry_row)),
        hashlib.sha256(b"".join(lines[:initial.intent_seq])).hexdigest(), initial.intent_seq,
        SCHEDULE.entry_ts, SCHEDULE.chase_ts,
    )
    state = ledger.reserve_dispatch(req, snapshot(SCHEDULE.entry_ts), now=SCHEDULE.entry_ts,
                                    expected_head=opening_head)
    buy = raw_order(req, policy, BUY, state="canceled", filled=6, average="9.98",
                    terminal=SCHEDULE.chase_ts)
    buy_obs = _order(buy)
    state = ledger.reconcile(snapshot(SCHEDULE.chase_ts, "9940.12", [buy_obs], [("XYZ", 6)]),
                             now=SCHEDULE.chase_ts, expected_head=state.chain_sha256)
    exit_req = PaperOrderRequest(
        "a", "EXIT", "XYZ", 6, Decimal("10"), stable_hash((exit_row, "10", 6)),
        hashlib.sha256(b"".join(lines[:exit_row["seq"]])).hexdigest(), exit_row["seq"],
        SCHEDULE.exit_ts, SCHEDULE.exit_ts+timedelta(seconds=60),
    )
    state = ledger.reserve_dispatch(
        exit_req, snapshot(SCHEDULE.exit_ts, "9940.12", [buy_obs], [("XYZ", 6)]),
        now=SCHEDULE.exit_ts, expected_head=state.chain_sha256,
    )
    sell_at = SCHEDULE.exit_ts+timedelta(seconds=1)
    sell = raw_order(exit_req, policy, SELL, state="filled", filled=6, average="10.48",
                     terminal=sell_at)
    sell_obs = _order(sell)
    state = ledger.reconcile(snapshot(sell_at, "10002.80", [buy_obs, sell_obs]),
                             now=sell_at, expected_head=state.chain_sha256)
    assert not state.blockers
    audit = tmp_path / "audit.jsonl"
    writer = Journal(audit)
    writer.submit({"kind": "worker_start", "authority": "RESEARCH_ONLY",
                   "authorization_sha256": pin(worker), "policy_sha256": policy.digest,
                   "ledger_head": opening_head})
    for feature_row, role in ((entry_row, "INITIAL"), (records[chase.intent_seq-1], "CHASE"),
                              (exit_row, "EXIT")):
        writer.submit({
            "kind": "worker_disposition", "authority": "RESEARCH_ONLY",
            "intent_seq": feature_row["seq"], "call_id": "a", "role": role,
            "source_record_sha256": stable_hash(feature_row),
            "disposition": "NOT_DISPATCHED" if role == "CHASE" else "DURABLE_DISPATCH",
            "reason": "CONDITIONAL_SUPPRESSION" if role == "CHASE" else "DURABLE_DISPATCH",
        })
    writer.submit({"kind": "worker_shutdown_final", "authority": "RESEARCH_ONLY",
                   "ledger_head": state.chain_sha256, "blockers": [],
                   "ts_utc": (CLOSE+timedelta(minutes=5)).isoformat()})
    writer.close()
    fills = [raw_fill("buy-fill", BUY, 6, 10, "9.98", SCHEDULE.entry_ts+timedelta(seconds=1), "buy"),
             raw_fill("sell-fill", SELL, 6, 6, "10.48", sell_at, "sell")]
    remote = {"cash": "10002.80", "orders": [buy, sell], "fills": fills,
              "activities": [*fills, {"id": "fee1", "activity_type": "FEE",
                                     "date": DAY, "net_amount": "-0.20"}]}
    cutoff = CLOSE+timedelta(minutes=6)
    venue = tmp_path / "venue.json"
    collect_venue_artifact(account_id=ACCOUNT, session_date=DAY_DATE, output=venue,
                           transport=transport_for(remote), clock=lambda: cutoff)
    opening = tmp_path / "opening.json"
    collect_opening_artifact(account_id=ACCOUNT, session_date=DAY_DATE, output=opening,
                             transport=transport_for({"cash": "10000", "orders": [], "fills": []}),
                             clock=lambda: opening_time)
    activity = tmp_path / "activity.json"
    collect_account_activity_artifact(
        account_id=ACCOUNT, session_date=DAY_DATE, cutoff=cutoff, output=activity,
        transport=transport_for(remote), clock=lambda: cutoff+timedelta(seconds=1),
    )
    collector, reviewer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    trust = write_json(tmp_path / "trust.json", {
        "schema": "scorpion.paper-outcome-trust.v1", "authority": "PAPER_ONLY",
        "source_id": "alpaca-equity-paper", "account_ref": ACCOUNT, "rules_sha256": RULES.sha256,
        "registered_ts_utc": (OPEN-timedelta(days=1)).isoformat(), "horizon_seconds": 180,
        "collector_id": "collector", "reviewer_id": "reviewer",
        "collector_public_key": collector.public_key().public_bytes_raw().hex(),
        "reviewer_public_key": reviewer.public_key().public_bytes_raw().hex(),
    })
    draft = tmp_path / "outcome-draft.json"
    prepare_outcome_draft(
        journal=journal, audit_path=audit, worker_config=worker, worker_pin=pin(worker),
        risk_path=risk, ledger_path=ledger.path, ledger_head=state.chain_sha256,
        trust_path=trust, trust_pin=pin(trust), source=venue, source_pin=pin(venue), output=draft,
    )
    outcome = json.loads(draft.read_bytes())
    outcome["reviewed_ts_utc"] = (CLOSE+timedelta(minutes=7)).isoformat()
    signed = write_json(tmp_path / "outcome.json", outcome)
    raw = signed.read_bytes()
    admission = PaperOutcomeAdmission(
        journal, trust, pin(trust), signed, venue,
        collector.sign(b"scorpion.paper-outcome-export.v1:collector\0"+raw).hex(),
        reviewer.sign(b"scorpion.paper-outcome-export.v1:reviewer\0"+raw).hex(),
        CLOSE+timedelta(minutes=10),
    )
    fees = write_fees(tmp_path / "fees.csv")
    inputs = RoundTripDraftInputs(
        admission, draft, pin(draft), audit, worker, pin(worker), risk, ledger.path,
        state.chain_sha256, opening, pin(opening), activity, pin(activity), fees, pin(fees),
    )
    return SimpleNamespace(inputs=inputs, remote=remote, collector=collector, reviewer=reviewer,
                           collected=CLOSE+timedelta(minutes=8), cutoff=cutoff,
                           ledger=ledger, initial=initial, chase=chase, tmp=tmp_path)


def test_complete_round_trip_is_rebuilt_then_independently_signed(campaign):
    c = campaign
    source, draft = c.tmp / "closeout-source.json", c.tmp / "closeout-draft.json"
    result = prepare_round_trip_draft(c.inputs, collected=c.collected, source_output=source,
                                      output=draft)
    assert result.exit_orders == 1 and result.suppressed_chases == 1
    assert result.reconstructed_cash_change_usd == Decimal("2.80")
    assert not result.certifies_economics and not result.authorizes_orders
    assert source.stat().st_mode & 0o077 == 0 and draft.stat().st_mode & 0o077 == 0
    payload = json.loads(draft.read_bytes())
    payload["reviewed_ts_utc"] = (c.collected+timedelta(seconds=1)).isoformat()
    reviewed = write_json(c.tmp / "reviewed-closeout.json", payload)

    def verify():
        raw = reviewed.read_bytes()
        return verify_round_trip_draft(
            c.inputs, source=source, source_pin=result.source_sha256,
            draft=draft, draft_pin=result.draft_sha256, reviewed=reviewed,
            collector_signature=c.collector.sign(b"scorpion.paper-round-trip.v1:collector\0"+raw).hex(),
            reviewer_signature=c.reviewer.sign(b"scorpion.paper-round-trip.v1:reviewer\0"+raw).hex(),
        )

    with localcontext() as context:
        context.prec = 6
        report = verify()
    assert not report.blockers and report.observed_net_round_trip_usd == Decimal("2.80")
    assert not report.authorizes_training and not report.resume_authorized
    payload["fees"][0]["fees_usd"] = "0.11"
    write_json(reviewed, payload)
    with pytest.raises(ValueError, match="modified frozen"):
        verify()
    c.inputs.fee_source.write_bytes(c.inputs.fee_source.read_bytes()+b"\n")
    with pytest.raises(ValueError, match="pin mismatch"):
        verify()


def test_explicit_fees_never_come_from_absence(campaign):
    c = campaign
    write_fees(c.inputs.fee_source, omit=True)
    wrong = replace(c.inputs, fee_pin=pin(c.inputs.fee_source))
    with pytest.raises(ValueError, match="missing explicit"):
        prepare_round_trip_draft(wrong, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")
    assert not (c.tmp / "no.json").exists()
    write_fees(c.inputs.fee_source, buy="0", sell="0", rebate="0")
    wrong = replace(c.inputs, fee_pin=pin(c.inputs.fee_source))
    with pytest.raises(ValueError, match="fees disagree"):
        prepare_round_trip_draft(wrong, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")


@pytest.mark.parametrize("kind", ["CSD", "DIV", "SPLIT", "UNKNOWN"])
def test_any_unexplained_account_movement_prevents_closeout(campaign, kind):
    c = campaign
    c.remote["activities"].append({"id": "unknown", "activity_type": kind, "net_amount": "0"})
    activity = c.tmp / "changed-activities.json"
    collect_account_activity_artifact(
        account_id=ACCOUNT, session_date=DAY_DATE, cutoff=c.cutoff, output=activity,
        transport=transport_for(c.remote), clock=lambda: c.cutoff+timedelta(seconds=1),
    )
    wrong = replace(c.inputs, activity_source=activity, activity_pin=pin(activity))
    with pytest.raises(ValueError, match="unsupported nontrade"):
        prepare_round_trip_draft(wrong, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")


def market_journal(path, *, withdrawal=False, future=False, gap=False):
    writer = Journal(path)
    writer.submit({"kind": "market_source_start", "authority": "PAPER_READ_ONLY",
                   "source_id": "independent-databento", "session_date": DAY,
                   "dataset": "XNAS.ITCH", "schema": "mbp-1", "tickers": ["XYZ"],
                   "ts_utc": (OPEN-timedelta(seconds=1)).isoformat()})
    target = SCHEDULE.entry_ts+timedelta(seconds=180)
    writer.submit({"kind": "market_quote", "symbol": "XYZ", "ts_event_ns": ns(target),
                   "recv_wall_ns": ns(target)+int(future), "bid": "10.00", "ask": "10.02"})
    if withdrawal:
        writer.submit({"kind": "market_withdrawal", "symbol": "XYZ",
                       "ts_event_ns": ns(target), "recv_wall_ns": ns(target)})
    if gap:
        writer.submit({"kind": "market_gap", "symbol": None, "recv_wall_ns": ns(target)})
    writer.submit({"kind": "market_source_end", "authority": "PAPER_READ_ONLY",
                   "source_id": "independent-databento",
                   "observed_through_ts_utc": (CLOSE+timedelta(minutes=6)).isoformat(),
                   "ts_utc": (CLOSE+timedelta(minutes=6)).isoformat()})
    writer.close()
    return path


def normalize(c, *, withdrawal=False, future=False, gap=False, coverage=False):
    quotes = market_journal(c.tmp / "independent-market.jsonl", withdrawal=withdrawal,
                           future=future, gap=gap)
    policy = write_json(c.tmp / "cost-policy.json", {
        "schema": "scorpion.paper-cost-policy.v1", "authority": "RESEARCH_ONLY",
        "trust_sha256": c.inputs.admission.expected_trust_sha256,
        "registered_ts_utc": (OPEN-timedelta(days=1)).isoformat(), "horizon_seconds": 180,
        "max_mark_age_ms": 3000, "market_source_id": "independent-databento",
        "benchmark": "INITIAL_DECISION_MID", "fee_scope": "ALL_ORDER_CHARGES_AND_REBATES_USD",
    })
    normalized = c.tmp / "normalized-cost-source.json"
    coverage_path = None
    if coverage:
        coverage_path = write_json(c.tmp / "coverage.json", {
            "session_date": DAY, "covered_from_ts_utc": OPEN.isoformat(),
            "covered_through_ts_utc": CLOSE.isoformat(), "expected_initial_routes": 1,
            "journal_complete": True, "ingress_complete": True, "no_feed_gaps": True,
        })
    source = prepare_cost_source(
        c.inputs.admission, outcome_draft=c.inputs.outcome_draft,
        outcome_draft_pin=c.inputs.outcome_draft_pin, cost_policy=policy, cost_policy_pin=pin(policy),
        fee_source=c.inputs.fee_source, fee_pin=c.inputs.fee_pin, quote_source=quotes,
        quote_pin=pin(quotes), collected=c.collected, output=normalized,
        coverage_source=coverage_path, coverage_pin=pin(coverage_path) if coverage_path else None,
    )
    kwargs = dict(outcome_draft=c.inputs.outcome_draft, outcome_draft_pin=c.inputs.outcome_draft_pin,
                  cost_policy=policy, cost_policy_pin=pin(policy), source=normalized,
                  source_pin=source.source_sha256, fee_source=c.inputs.fee_source,
                  quote_source=quotes, output=c.tmp / "cost-draft.json")
    if coverage_path is not None:
        kwargs["coverage_source"] = coverage_path
    return normalized, kwargs


def test_v3_cost_source_recompiles_all_raw_semantics(campaign):
    c = campaign
    normalized, kwargs = normalize(c)
    receipt = prepare_cost_draft(c.inputs.admission, **kwargs)
    assert receipt.raw_semantics_verified and receipt.mark_rows == 1 and not receipt.withheld
    material = json.loads(normalized.read_bytes())
    material["quotes"][0]["ask"] = "10.50"
    write_json(normalized, material)
    kwargs.update(source_pin=pin(normalized), output=c.tmp / "tampered-cost-draft.json")
    with pytest.raises(ValueError, match="differs from raw"):
        prepare_cost_draft(c.inputs.admission, **kwargs)
    assert not kwargs["output"].exists()


@pytest.mark.parametrize("options", [{"withdrawal": True}, {"gap": True}, {"future": True}])
def test_raw_invalidations_and_submicrosecond_future_receipts_withhold_mark(campaign, options):
    c = campaign
    _, kwargs = normalize(c, **options)
    receipt = prepare_cost_draft(c.inputs.admission, **kwargs)
    assert receipt.mark_rows == 0
    assert receipt.withheld == (("a", "CAUSAL_MARK_UNAVAILABLE"),)


def test_raw_artifact_replay_and_duplicate_activity_refusal(campaign):
    c = campaign
    receipt, view = replay_opening_artifact(c.inputs.opening_source, c.inputs.opening_pin,
                                           account=ACCOUNT, day=DAY_DATE)
    assert view.cash == 10000 and receipt.kind == "opening"
    receipt, activities = replay_account_activity_artifact(
        c.inputs.activity_source, c.inputs.activity_pin, account=ACCOUNT, day=DAY_DATE,
    )
    assert len(activities) == 3 and receipt.kind == "activities"
    assert b"synthetic-fixture-secret" not in c.inputs.activity_source.read_bytes()
    c.remote["activities"].append(c.remote["activities"][0])
    with pytest.raises(ValueError, match="duplicate account"):
        collect_account_activity_artifact(
            account_id=ACCOUNT, session_date=DAY_DATE, cutoff=c.cutoff,
            output=c.tmp / "duplicate.json", transport=transport_for(c.remote),
            clock=lambda: c.cutoff+timedelta(seconds=1),
        )
    assert not (c.tmp / "duplicate.json").exists()


def test_fee_statement_identity_duplicates_and_market_clock_regression(tmp_path):
    path = write_fees(tmp_path / "fees.csv")
    with path.open("a") as handle:
        handle.write(f"{ACCOUNT},{DAY},{BUY},USD,0,0\n")
    with pytest.raises(ValueError, match="duplicate"):
        parse_fee_statement(path, pin(path), account=ACCOUNT, day=DAY_DATE, orders={BUY, SELL})
    path = market_journal(tmp_path / "market.jsonl", future=True, withdrawal=True)
    with pytest.raises(ValueError, match="clock regressed"):
        parse_market_receipts(path, pin(path), source_id="independent-databento",
                              day=DAY_DATE, tickers={"XYZ"})


def test_closeout_rejects_missing_account_fill_and_changed_opening_cash(campaign):
    c = campaign
    c.remote["activities"] = c.remote["activities"][1:]
    missing = c.tmp / "missing-activities.json"
    collect_account_activity_artifact(
        account_id=ACCOUNT, session_date=DAY_DATE, cutoff=c.cutoff, output=missing,
        transport=transport_for(c.remote), clock=lambda: c.cutoff+timedelta(seconds=1),
    )
    inputs = replace(c.inputs, activity_source=missing, activity_pin=pin(missing))
    with pytest.raises(ValueError, match="fill roster mismatch"):
        prepare_round_trip_draft(inputs, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")
    changed = c.tmp / "changed-opening.json"
    collect_opening_artifact(account_id=ACCOUNT, session_date=DAY_DATE, output=changed,
                             transport=transport_for({"cash": "10000.01", "orders": [], "fills": []}),
                             clock=lambda: OPEN-timedelta(seconds=2))
    inputs = replace(c.inputs, opening_source=changed, opening_pin=pin(changed))
    with pytest.raises(ValueError, match="opening cash conflicts"):
        prepare_round_trip_draft(inputs, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")


def test_raw_capture_phase_and_timezone_are_enforced_before_network(tmp_path, monkeypatch):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "synthetic")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "synthetic")

    def forbidden(*args):
        raise AssertionError("network must not run")

    for now in (OPEN+timedelta(seconds=1), OPEN.replace(tzinfo=None)):
        with pytest.raises(ValueError):
            collect_opening_artifact(account_id=ACCOUNT, session_date=DAY_DATE,
                                     output=tmp_path / "opening.json", transport=forbidden,
                                     clock=lambda now=now: now)
    with pytest.raises(ValueError):
        collect_account_activity_artifact(account_id=ACCOUNT, session_date=DAY_DATE,
                                          cutoff=OPEN, output=tmp_path / "activity.json",
                                          transport=forbidden, clock=lambda: CLOSE)


def test_all_account_activity_pagination_proves_exhaustion(tmp_path, monkeypatch):
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_KEY", "synthetic")
    monkeypatch.setenv("SCORPION_ALPACA_PAPER_SECRET", "synthetic")
    page = [{"id": f"activity-{i}", "activity_type": "FEE", "date": DAY, "net_amount": "0"}
            for i in range(100)]
    calls = []

    def paginated(req, timeout):
        assert req.method == "GET"
        if urlsplit(req.full_url).path == "/v2/account":
            return 200, json.dumps({"id": ACCOUNT, "currency": "USD"}).encode()
        params = parse_qs(urlsplit(req.full_url).query)
        assert "activity_types" not in params
        calls.append(params)
        if "page_token" in params:
            assert params["page_token"] == ["activity-99"]
            return 200, b"[]"
        return 200, json.dumps(page).encode()

    path = tmp_path / "activities.json"
    receipt = collect_account_activity_artifact(account_id=ACCOUNT, session_date=DAY_DATE,
                                                cutoff=CLOSE, output=path, transport=paginated,
                                                clock=lambda: CLOSE+timedelta(seconds=1))
    assert len(calls) == 4 and receipt.requests == 6
    _, rows = replay_account_activity_artifact(path, pin(path), account=ACCOUNT, day=DAY_DATE)
    assert len(rows) == 100
    archive = json.loads(path.read_bytes())
    archive["responses"][1]["path"] = "/v2/account/activities"
    write_json(path, archive)
    with pytest.raises(ValueError, match="request sequence"):
        replay_account_activity_artifact(path, pin(path), account=ACCOUNT, day=DAY_DATE)


def test_new_collectors_require_explicit_cli_authorization():
    import argparse

    from scorpion.paper_evidence_cli import register_evidence_commands

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    register_evidence_commands(sub)
    with pytest.raises(SystemExit):
        parser.parse_args(["paper-collect-opening", "--account-id", ACCOUNT,
                           "--session-date", DAY, "--out", "uncreated.json"])
    with pytest.raises(SystemExit):
        parser.parse_args(["paper-collect-market", "--source-id", "independent-databento",
                           "--session-date", DAY, "--tickers", "XYZ", "--out", "uncreated.json"])


def test_independent_market_capture_publishes_private_complete_source_only(tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime

    from scorpion import paper_raw_evidence as raw
    from scorpion.session_service import journal_receipt_path

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return OPEN-timedelta(seconds=2)

    monkeypatch.setattr(raw, "datetime", FixedClock)

    async def synthetic_collect(source_id, day, tickers, started, until, output):
        market_journal(output)

    monkeypatch.setattr(raw, "_collect_market_into", synthetic_collect)
    output = tmp_path / "independent-market.jsonl"
    result = asyncio.run(raw.collect_market_receipts(
        source_id="independent-databento", session_date=DAY_DATE, tickers=("XYZ",), output=output,
    ))
    assert result.source_artifact_sha256 == pin(output) and result.normalized_quote_rows == 1
    assert output.stat().st_mode & 0o077 == 0
    assert journal_receipt_path(output).stat().st_mode & 0o077 == 0

    async def failed_collect(source_id, day, tickers, started, until, output):
        output.write_bytes(b"partial")
        raise OSError("synthetic failure")

    monkeypatch.setattr(raw, "_collect_market_into", failed_collect)
    failed = tmp_path / "failed-market.jsonl"
    with pytest.raises(OSError, match="synthetic failure"):
        asyncio.run(raw.collect_market_receipts(
            source_id="independent-databento", session_date=DAY_DATE, tickers=("XYZ",), output=failed,
        ))
    assert not failed.exists() and not journal_receipt_path(failed).exists()


def test_independently_pinned_coverage_survives_raw_recompile_and_stage2(campaign):
    c = campaign
    _, kwargs = normalize(c, coverage=True)
    receipt = prepare_cost_draft(c.inputs.admission, **kwargs)
    draft = kwargs.pop("output")
    data = json.loads(draft.read_bytes())
    assert data["session_coverage"]["expected_initial_routes"] == 1
    data["reviewed_ts_utc"] = (c.collected+timedelta(seconds=1)).isoformat()
    reviewed = write_json(c.tmp / "reviewed-cost.json", data)
    raw = reviewed.read_bytes()
    report = verify_cost_draft(
        c.inputs.admission, **kwargs, draft=draft, draft_pin=receipt.draft_sha256,
        reviewed=reviewed,
        collector_signature=c.collector.sign(b"scorpion.paper-cost-export.v1:collector\0"+raw).hex(),
        reviewer_signature=c.reviewer.sign(b"scorpion.paper-cost-export.v1:reviewer\0"+raw).hex(),
    )
    assert report.session_coverage is not None and not report.session_coverage.reasons
    kwargs.pop("coverage_source")
    with pytest.raises(ValueError, match="coverage source and independent pin"):
        prepare_cost_draft(c.inputs.admission, **kwargs, output=c.tmp / "missing-coverage.json")


@pytest.mark.parametrize("order_id", [BUY, "unknown-order"])
def test_allocated_fee_conflicts_cannot_hide_behind_equal_account_total(campaign, order_id):
    c = campaign
    c.remote["activities"][-1]["order_id"] = order_id
    activity = c.tmp / "allocated-fees.json"
    collect_account_activity_artifact(
        account_id=ACCOUNT, session_date=DAY_DATE, cutoff=c.cutoff, output=activity,
        transport=transport_for(c.remote), clock=lambda: c.cutoff+timedelta(seconds=1),
    )
    inputs = replace(c.inputs, activity_source=activity, activity_pin=pin(activity))
    with pytest.raises(ValueError, match="unknown order|explicit allocation"):
        prepare_round_trip_draft(inputs, collected=c.collected,
                                 source_output=c.tmp / "no-source.json", output=c.tmp / "no.json")
