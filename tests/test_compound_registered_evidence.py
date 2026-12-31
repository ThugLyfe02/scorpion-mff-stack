"""Adversarial prospective settlement fixtures; no network, market claims or capital."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound.certification import CampaignRequirements
from scorpion.compound.ledger import Event, IntegrityError, Lake, digest, utc
from scorpion.compound.registered import register, settle, settle_due
from scorpion.compound.supervisor import ResearchPolicy, Supervisor

T = datetime(2026, 10, 1, 14, tzinfo=UTC)
P = ResearchPolicy("runtime", "quotes", "b" * 64)
R = CampaignRequirements(1, 1, 1, 0)
RUNTIME_HASH = "c" * 64
QUOTE_HASH = "d" * 64
CONTRACT = "SPY|CALL|600|2026-10-16"


def reg(
    lake,
    *,
    pipeline="p",
    policy=P,
    start=T,
    end=T + timedelta(seconds=40),
    now=T - timedelta(seconds=5),
    windows=None,
    requirements=R,
):
    return register(
        lake,
        pipeline,
        policy,
        requirements,
        start=start,
        end=end,
        coverage_windows=windows if windows is not None else [(start, end)],
        runtime_policy_hash=RUNTIME_HASH,
        subscription_hash=QUOTE_HASH,
        max_pulse_gap_seconds=30,
        processing_grace_seconds=0,
        now=now,
    )


def event(lake, kind, source, key, when, payload, subject=CONTRACT, provenance="OBSERVED"):
    stamp = utc(when)
    return lake.append(
        [Event(kind, source, key, subject, stamp, stamp, provenance, payload)],
        now=when,
    )[0]


def pulses(lake, when, key, *, quote_hash=QUOTE_HASH, session="session", caught_up=True):
    event(
        lake,
        "OBSERVATION_CHECKPOINT",
        "runtime-checkpoint:runtime",
        key,
        when,
        {
            "policy_hash": RUNTIME_HASH,
            "caught_up": caught_up,
            "mode": "HEARTBEAT",
        },
    )
    event(
        lake,
        "OBSERVATION_CHECKPOINT",
        "quote-session:quotes",
        key,
        when,
        {
            "subscription_hash": quote_hash,
            "action": "HEARTBEAT",
            "session": session,
        },
    )


def quote(lake, when, key, bid, ask, depth=10):
    event(
        lake,
        "QUOTE",
        "quotes",
        key,
        when,
        {
            "bid": bid,
            "ask": ask,
            "bid_depth": depth,
            "ask_depth": depth,
        },
    )


def opportunity(lake):
    pulses(lake, T, "start")
    quote(lake, T, "q0", 99.98, 100)
    origin = T + timedelta(seconds=1)
    quote(lake, origin, "q1", 100, 100.02)
    event(
        lake,
        "SIGNAL",
        "runtime",
        "signal",
        origin,
        {
            "hypothetical_side": 1,
            "hypothetical_size": 1,
            "tick_size": 0.01,
        },
    )
    worker = Supervisor(lake, "p", P, "worker")
    assert worker.step(now=origin)["completed"] == 1
    quote(lake, origin + timedelta(milliseconds=100), "q2", 100.01, 100.03)
    quote(lake, origin + timedelta(milliseconds=250), "q3", 100.03, 100.05)
    quote(lake, origin + timedelta(seconds=10), "q4", 101, 101.02)
    assert worker.step(now=origin + timedelta(seconds=15))["completed"] == 2
    return worker


def test_locked_campaign_reproducible_economics_and_idempotency(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    opportunity(lake)
    pulses(lake, T + timedelta(seconds=29), "end")
    close = T + timedelta(seconds=60)
    r = settle(lake, identity, now=close)
    assert r["status"] == "REGISTERED_GATES_MET"
    assert r["scored"] == 1
    assert r["observation_coverage"]["complete"]
    econ = r["execution_evidence"]
    assert econ["verified_grids"] == 1 and econ["opportunities"] == 1
    assert len(econ["cells"]) == 35 and len(econ["paired_latency"]) == 30
    both = next(
        x
        for x in econ["paired_latency"]
        if (x["style"], x["fast_ms"], x["slow_ms"]) == ("CROSS", 100, 250)
    )
    assert both["supported"] == 1 and both["mean_bps"] > 0
    passive = [x for x in econ["cells"] if x["style"] == "PASSIVE"]
    assert all(x["unknown"] == 1 and x["mean_bps"] is None for x in passive)
    assert econ["actual_fill_claim"] is False and r["promotion_authority"] is False
    # Later observed data cannot alter a completed registration.
    pulses(lake, close + timedelta(seconds=1), "late")
    assert settle(lake, identity, now=close + timedelta(seconds=2)) == r
    assert settle_due(lake, now=close + timedelta(seconds=3))["settled"] == []
    assert len(lake.records(kind="CAMPAIGN_SEAL")) == 1


def test_late_registration_overlap_and_early_settlement_refused(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    with pytest.raises(IntegrityError, match="precede"):
        reg(lake, now=T)
    identity = reg(lake)
    assert reg(lake, now=T + timedelta(seconds=1)) == identity
    with pytest.raises(IntegrityError, match="overlapping"):
        reg(lake, pipeline="other")
    with pytest.raises(IntegrityError, match="deadline"):
        settle(lake, identity, now=T + timedelta(seconds=57))
    assert not lake.records(kind="CAMPAIGN_SEAL")
    with pytest.raises(ValueError, match="window"):
        reg(lake, windows=[(T - timedelta(seconds=1), T)])


def test_concurrent_registrations_single_winner(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")

    def try_reg(label):
        try:
            return reg(lake, pipeline=label)
        except IntegrityError:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(try_reg, ["p1", "p2", "p3", "p4"]))
    assert sum(v is not None for v in ids) == 1
    assert len(lake.records(kind="CAMPAIGN_REGISTRATION")) == 1


def test_no_trade_day_preserves_outage_and_empty_denominator(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    # A single pulse proves neither the whole window nor complete scope.
    pulses(lake, T + timedelta(seconds=1), "only", quote_hash="e" * 64)
    r = settle(lake, identity, now=T + timedelta(seconds=90))
    assert r["status"] == "NOT_QUALIFIED"
    assert r["eligible_signals"] == r["execution_evidence"]["opportunities"] == 0
    assert not r["observation_coverage"]["complete"]
    assert r["observation_coverage"]["windows"][0]["invalid_scope_or_restart_events"] == 1
    assert r["execution_evidence"]["cells"][0]["mean_bps"] is None


def test_late_outcome_and_execution_never_repair_missingness(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    pulses(lake, T, "start")
    quote(lake, T, "q0", 99.98, 100)
    origin = T + timedelta(seconds=1)
    quote(lake, origin, "q1", 100, 100.02)
    event(
        lake,
        "SIGNAL",
        "runtime",
        "s",
        origin,
        {
            "hypothetical_side": 1,
            "hypothetical_size": 1,
            "tick_size": 0.01,
        },
    )
    worker = Supervisor(lake, "p", P, "worker")
    worker.step(now=origin)
    quote(lake, origin + timedelta(seconds=10), "q2", 101, 101.02)
    pulses(lake, T + timedelta(seconds=29), "end")
    # A scheduler outage delays job completion until after fixed settlement.
    worker.step(now=T + timedelta(seconds=80))
    r = settle(lake, identity, now=T + timedelta(seconds=81))
    assert r["missing"] == 1 and r["scored"] == 0
    assert r["execution_evidence"]["unmodeled_reasons"] == {"MISSING_OUTPUT": 1}
    assert r["worst_case_missing_adjusted_improvement"] == -0.75


def test_output_fabrication_fails_loudly(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    opportunity(lake)
    # A distinct output for the same signal is an integrity error, not another data point.
    original = lake.records(kind="COUNTERFACTUAL")[0]
    modified = dict(original.body["payload"])
    modified["known_values"] += 1
    event(
        lake, "COUNTERFACTUAL", "supervised-execution", "forged", T + timedelta(seconds=20), modified
    )
    with pytest.raises(IntegrityError, match="duplicate"):
        settle(lake, identity, now=T + timedelta(seconds=90))
    assert len(lake.records(kind="CAMPAIGN_SEAL")) == 1
    assert not lake.records(kind="CAMPAIGN_EVIDENCE")


def test_schedule_cannot_hide_unexpected_signals(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake, windows=[(T, T + timedelta(seconds=10))])
    pulses(lake, T + timedelta(seconds=1), "pulse")
    event(lake, "SIGNAL", "runtime", "outside", T + timedelta(seconds=20), {})
    r = settle(lake, identity, now=T + timedelta(seconds=90))
    assert r["eligible_signals"] == 1
    assert r["observation_coverage"]["signals_outside_schedule"] == 1
    assert r["status"] == "NOT_QUALIFIED"


def test_historical_inputs_do_not_count_as_prospective(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    pulses(lake, T, "start")
    event(
        lake, "SIGNAL", "runtime", "historical", T + timedelta(seconds=1), {}, provenance="HISTORICAL"
    )
    pulses(lake, T + timedelta(seconds=29), "end")
    r = settle(lake, identity, now=T + timedelta(seconds=90))
    assert r["eligible_signals"] == 0 and r["observation_coverage"]["complete"]
    assert r["status"] == "NOT_QUALIFIED"


def test_registration_id_pins_requirements_and_policy(tmp_path):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    registration = lake.records(kind="CAMPAIGN_REGISTRATION")[0]
    assert registration.event_id == identity
    assert registration.body["source_id"] == "register:" + digest(registration.body["payload"])
    with pytest.raises(IntegrityError, match="overlap"):
        reg(lake, requirements=CampaignRequirements(2, 1, 1, 0))


def test_verifier_upgrade_cannot_silently_reinterpret_registration(tmp_path, monkeypatch):
    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    monkeypatch.setattr("scorpion.compound.registered.verifier_hash", lambda: "f" * 64)
    with pytest.raises(IntegrityError, match="registration"):
        settle(lake, identity, now=T + timedelta(seconds=90))
    assert not lake.records(kind="CAMPAIGN_EVIDENCE")


def test_evidence_room_does_not_export_subject_or_claim_external_attestation(tmp_path):
    from scorpion.compound.evidence_room import inventory, publish_inventory
    from scorpion.compound.ledger import canonical

    lake = Lake(tmp_path / "lake.sqlite")
    identity = reg(lake)
    anchor = lake.head()
    opportunity(lake)
    pulses(lake, T + timedelta(seconds=29), "end")
    settled = settle(lake, identity, now=T + timedelta(seconds=90))
    report = inventory(lake, retained_anchor=anchor)
    assert report["registered_campaigns"][0]["evidence_id"] == settled["evidence_id"]
    assert report["continuity"] == "MATCHED_RETAINED_NONEMPTY_ANCHOR"
    assert report["external_broker_pnl_verified"] is False
    assert CONTRACT not in canonical(report)
    published = publish_inventory(lake, tmp_path / "room")
    assert publish_inventory(lake, tmp_path / "room") == published
    assert published["continuity"] == "LOCAL_CHAIN_ONLY"
