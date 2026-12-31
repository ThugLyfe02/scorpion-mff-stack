from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound.ledger import Event, IntegrityError, Lake, utc
from scorpion.compound.observer import observe
from scorpion.compound.queue import ResearchQueue
from scorpion.compound.supervisor import ResearchPolicy, Supervisor, campaign_health

T = datetime(2026, 1, 2, 14, 0, tzinfo=UTC)
POLICY = ResearchPolicy("signals", "quotes", "a" * 64)


def quote(lake, seq, offset, bid=100.0, ask=100.02, depth=100):
    now = T + timedelta(seconds=offset)
    return observe(
        lake,
        {
            "source_id": str(seq),
            "subject": "XYZ",
            "occurred": utc(now),
            "payload": {"bid": bid, "ask": ask, "bid_depth": depth, "ask_depth": depth},
        },
        source="quotes",
        kind="QUOTE",
        now=now,
    )


def signal(lake, seq="s"):
    return observe(
        lake,
        {
            "source_id": seq,
            "subject": "XYZ",
            "occurred": utc(T),
            "payload": {"hypothetical_side": 1, "hypothetical_size": 10, "tick_size": 0.01},
        },
        source="signals",
        kind="SIGNAL",
        now=T,
    )


def seeded(tmp_path):
    lake = Lake(tmp_path / "test.sqlite")
    quote(lake, 1, -1, 99.98, 100)
    quote(lake, 2, 0)
    signal(lake)
    return lake


def test_restart_prospective_campaign_and_counterfactual(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w1")
    assert worker.step(now=T)["completed"] == 1
    (case,) = lake.records(kind="CAMPAIGN_CASE")
    assert case.body["payload"]["status"] == "ENROLLED"
    assert case.body["payload"]["disposition"] == "ABSTAIN"
    assert not case.body["payload"]["execution_authority"]
    assert len(case.body["payload"]["quote_ids"]) == 2
    quote(lake, 3, 0.25)
    quote(lake, 4, 10, 101, 101.02)
    worker = Supervisor(lake, "p", POLICY, "w2")
    assert worker.step(now=T + timedelta(seconds=15))["completed"] == 2
    (result,) = lake.records(kind="CAMPAIGN_RESULT")
    assert result.body["payload"]["status"] == "SCORED"
    assert result.body["payload"]["paired_improvement"] > 0
    (execution,) = lake.records(kind="COUNTERFACTUAL")
    assert len(execution.body["payload"]["alternatives"]) == 35
    health = campaign_health(lake, "p")
    assert health["scored"] == health["discovered_signals"] == 1
    assert worker.step(now=T + timedelta(seconds=16))["completed"] == 0
    lake.verify()


def test_missing_outcomes_preserved_and_late_quote_cannot_reopen(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w")
    worker.step(now=T)
    worker.step(now=T + timedelta(seconds=15))
    (result,) = lake.records(kind="CAMPAIGN_RESULT")
    assert result.body["payload"]["reason"] == "MISSING_ENDPOINT"
    observe(
        lake,
        {
            "source_id": "late",
            "subject": "XYZ",
            "occurred": utc(T + timedelta(seconds=10)),
            "payload": {"bid": 100, "ask": 101, "bid_depth": 1, "ask_depth": 2},
        },
        source="quotes",
        kind="QUOTE",
        now=T + timedelta(seconds=16),
    )
    worker.step(now=T + timedelta(seconds=17))
    assert lake.records(kind="CAMPAIGN_RESULT") == (result,)
    assert campaign_health(lake, "p")["not_scored"] == 1


def test_missed_enrollment_and_historical_excluded(tmp_path):
    lake = seeded(tmp_path)
    lake.append(
        [Event("SIGNAL", "signals", "historical", "XYZ", utc(T), utc(T), "HISTORICAL", {})], now=T
    )
    worker = Supervisor(lake, "p", POLICY, "w")
    worker.step(now=T + timedelta(seconds=3))
    (case,) = lake.records(kind="CAMPAIGN_CASE")
    assert case.body["payload"]["reason"] == "MISSED_PROSPECTIVE_ENROLLMENT"
    assert campaign_health(lake, "p")["missed_before_enrollment"] == 1


def test_lease_fencing_and_atomic_followup(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w")
    queue = worker.queue
    assert queue.discover() == (3, 1)
    stale = queue.claim("old", now=T, lease_seconds=1)
    assert stale is not None
    replacement = queue.claim("new", now=T + timedelta(seconds=1), lease_seconds=30)
    assert replacement is not None
    assert stale.job_id == replacement.job_id and replacement.attempts == 2
    output, followups = worker._enroll(replacement, T + timedelta(seconds=1))
    with pytest.raises(IntegrityError):
        queue.finish(stale, output, followups=followups, now=T + timedelta(seconds=1))
    assert not lake.records(kind="CAMPAIGN_CASE")
    queue.finish(replacement, output, followups=followups, now=T + timedelta(seconds=1))
    assert queue.state()["jobs"]["ENROLL:DONE"] == 1
    assert queue.state()["jobs"]["SCORE:READY"] == 1
    with pytest.raises(IntegrityError):
        ResearchQueue(lake, "p", {**POLICY.checked(), "fee_bps": 100})
    lake.verify()


def test_observer_retry_dedup_and_conflict(tmp_path):
    lake = seeded(tmp_path)
    original = lake.records(kind="SIGNAL")[0]
    p = original.body["payload"]
    msg = {"source_id": "s", "subject": "XYZ", "occurred": utc(T), "payload": p}
    assert (
        observe(lake, msg, source="signals", kind="SIGNAL", now=T + timedelta(seconds=1))
        == original.event_id
    )
    with pytest.raises(IntegrityError):
        observe(
            lake,
            {**msg, "subject": "OTHER"},
            source="signals",
            kind="SIGNAL",
            now=T + timedelta(seconds=1),
        )
    with pytest.raises(ValueError):
        observe(
            lake,
            {**msg, "payload": {"broker_order": "unauthorized"}},
            source="signals",
            kind="SIGNAL",
            now=T,
        )


def test_reconstruct_queue_after_restart_and_detect_missing_mutable_state(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w")
    worker.step(now=T)
    quote(lake, 3, 10, 101, 101.02)
    worker.step(now=T + timedelta(seconds=15))
    restarted = Supervisor(lake, "p", POLICY, "w2")
    assert restarted.queue.reconcile() == {"verified_jobs": 3, "audited_jobs": 3}
    with lake.connection() as db:
        db.execute("DELETE FROM compound_jobs WHERE stage='SCORE'")
    with pytest.raises(IntegrityError, match="inventory"):
        restarted.queue.reconcile()


def test_retry_exhaustion_is_terminal_and_reconstructable(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w")
    queue = worker.queue
    queue.discover()
    now = T
    for attempt in range(1, 5):
        job = queue.claim("unstable", now=now)
        assert job is not None and job.stage == "ENROLL" and job.attempts == attempt
        queue.fail(job, "TEST_PROVIDER_FAILURE", now=now)
        now += timedelta(seconds=2**attempt)
    assert queue.state()["jobs"]["ENROLL:DEAD"] == 1
    assert queue.reconcile() == {"verified_jobs": 2, "audited_jobs": 1}
    health = campaign_health(lake, "p")
    assert health["without_case"] == 1 and health["cases"] == 0
    assert health["jobs"]["ENROLL:DEAD"] == 1


def test_counterfactual_no_economics_without_full_exit_depth(tmp_path):
    lake = seeded(tmp_path)
    worker = Supervisor(lake, "p", POLICY, "w")
    worker.step(now=T)
    quote(lake, 3, 0.25, depth=100)
    quote(lake, 4, 10, 101, 101.02, depth=1)
    worker.step(now=T + timedelta(seconds=15))
    (replay,) = lake.records(kind="COUNTERFACTUAL")
    scenarios = replay.body["payload"]["alternatives"]
    close_limited = [a for a in scenarios if a["status"] == "EXIT_DEPTH_INSUFFICIENT"]
    assert close_limited
    assert all(a["economic_value_bps"] is None for a in close_limited)
