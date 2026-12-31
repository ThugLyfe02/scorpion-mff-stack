from datetime import timedelta

import pytest
from test_compound_execution_trials import T, campaign

from scorpion.compound import execution_genome as genome
from scorpion.compound import execution_truth as truth
from scorpion.compound import failure_replay, regime_memory, research_frontier
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import IntegrityError, Lake
from scorpion.compound.registered import settle


def test_causal_regime_composition_and_bounded_change():
    old = regime_memory.fingerprint(
        [
            genome.Row("a", "d", "TIGHT_DEEP", "q", {("CROSS", 250): 10}),
            genome.Row("b", "d", genome.UNKNOWN, None, {}),
        ]
    )
    new = regime_memory.fingerprint([genome.Row("c", "d", "WIDE_THIN", "q", {("CROSS", 250): -5})])
    change = regime_memory.drift(old, new)
    assert change["total_variation"] == 1
    unknown = next(r for r in old["regimes"] if r["regime"] == genome.UNKNOWN)
    assert unknown["session_balanced_clipped_value_bounds"] == [-50, 50]
    with pytest.raises(IntegrityError, match="identity"):
        regime_memory.fingerprint([genome.Row("a", "d", "FUTURE_CONTEXT", None, {})])


def test_sealed_regime_and_replay_queue_is_idempotent(tmp_path, monkeypatch):
    lake = Lake(tmp_path / "lake")
    rid, _, close = campaign(lake, T, 1, "replay-failure")
    settle(lake, rid, now=close)
    original = truth.reference

    def corrupted(*args, **kwargs):
        records = original(*args, **kwargs)
        records[0]["status"] = "CORRUPT"
        return records

    monkeypatch.setattr(truth, "reference", corrupted)
    truth.audit(lake, rid, now=close + timedelta(seconds=1))
    research_frontier.run_due(lake, now=close + timedelta(seconds=2))
    replay = failure_replay.run_due(lake)
    assert replay["replayed"][0]["status"] == "FAILURE_REPRODUCED"
    assert failure_replay.run_due(lake)["replayed"] == []
    assert inventory(lake)["execution_failure_replay"]["replays"] == 1
    assert len(regime_memory.run_due(lake)["fingerprints"]) == 1
    assert regime_memory.run_due(lake)["fingerprints"] == []
    assert inventory(lake)["regime_memory"]["campaigns"] == 1
