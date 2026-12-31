import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from test_institutional_observatory import S, T

from scorpion import institutional_asset_journal as journal
from scorpion.institutional_benchmark import Case, Forecast, Outcome, evaluate, validate_plan
from scorpion.institutional_book import BookEvent
from scorpion.institutional_contagion_atlas import Edge, analyze
from scorpion.institutional_cross_asset import Observation
from scorpion.institutional_evidence_atlas import HORIZONS, AsOfQuotes, Window, analyze_windows
from scorpion.institutional_execution_twin import Scenario
from scorpion.institutional_execution_twin import evaluate as evaluate_twin
from scorpion.institutional_flow import Print, Quote
from scorpion.institutional_intelligence_cli import atlas_manifest, twin_manifest
from scorpion.provenance import stable_hash


def token(i: int) -> str:
    return f"{i:032x}"


def atlas_inputs() -> tuple[tuple[Window, ...], tuple[Print, ...], tuple[Quote, ...]]:
    window = Window(token(1), "XYZ", token(2), T, T+S)
    prints = (Print("p", "XYZ", "TRF", T+S//2, T+S//2+1, 101*S, 10,
                    "REGULAR", reported_side="BUY"),)
    quotes = (Quote("XYZ", T-10, T-9, 99*S, 101*S, 100, 100),
              Quote("XYZ", T+S-10, T+S-9, 100*S, 102*S, 100, 100),
              *(Quote("XYZ", T+S+h-10, T+S+h-9, 101*S, 103*S, 100, 100)
                for h in HORIZONS))
    return (window,), prints, quotes


def atlas() -> dict[str, Any]:
    return analyze_windows(*atlas_inputs(), venue_map={"TRF": "OFF_EXCHANGE"},
                           as_of_ns=T+100*S, quote_age_ns=2*S, report_delay_ns=S,
                           data_class="SYNTHETIC")


def test_dna_markouts_and_no_ownership_claim() -> None:
    r = atlas()
    w = r["windows"][0]
    assert w["fingerprint"]["observed_volume"] == 10
    assert w["fingerprint"]["off_exchange_share"] == {"numerator": 1, "denominator": 1}
    assert w["estimated_direction"] == 1
    assert w["observed_markouts"][0]["signed_followthrough_bps"] == 99
    assert r["certifies_performance"] is r["causal_impact_verified"] is False
    assert all(c["signed_markout_quantiles"] is None for c in r["cohorts"])


def test_missing_horizon_and_future_quote_not_used() -> None:
    windows, prints, quotes = atlas_inputs()
    # Remove last horizon quote and replace with later receipt.
    delayed = replace(quotes[-1], known_ns=T+S+HORIZONS[-1]+1)
    r = analyze_windows(windows, prints, (*quotes[:-1], delayed),
                        venue_map={"TRF": "OFF_EXCHANGE"}, as_of_ns=T+100*S,
                        quote_age_ns=2*S, report_delay_ns=S, data_class="SYNTHETIC")
    assert r["windows"][0]["observed_markouts"][-1]["midpoint_change_bps"] is None


def test_asof_quote_conflict_and_late_old() -> None:
    older = Quote("XYZ", T, T+100, 10, 12, 10, 10)
    newer = Quote("XYZ", T+10, T+11, 20, 22, 10, 10)
    assert AsOfQuotes((older, newer)).at(T+200, S) == newer
    conflict = replace(newer, bid_nano=19, known_ns=T+12)
    assert AsOfQuotes((older, newer, conflict)).at(T+200, S) is None


@pytest.mark.parametrize("mode", ["same_identity", "overlap", "group_overlap", "unelapsed"])
def test_dna_rejects_overlapping_or_unelapsed(mode: str) -> None:
    windows, prints, quotes = atlas_inputs()
    w = windows[0]
    cutoff = T+100*S
    if mode == "same_identity":
        windows = (w, replace(w, start_ns=T+80*S, end_ns=T+81*S))
    elif mode == "overlap":
        windows = (w, replace(w, identity=token(9), leakage_group=token(10)))
    elif mode == "group_overlap":
        windows = (w, replace(w, identity=token(9), instrument="ABC"))
    else:
        cutoff = T+10*S
    with pytest.raises(ValueError):
        analyze_windows(windows, prints, quotes, venue_map={"TRF": "OFF_EXCHANGE"},
                        as_of_ns=cutoff, quote_age_ns=2*S, report_delay_ns=S,
                        data_class="SYNTHETIC")


def ev(seq: int, action: str, order: str = "", side: str = "",
       price: int = 0, qty: int = 0, *, time: int | None = None) -> BookEvent:
    ts = T+seq if time is None else time
    return BookEvent("V", "XYZ", seq, ts, ts+1, action, order, side, price, qty)


def queue_inputs() -> tuple[Scenario, tuple[BookEvent, ...]]:
    scenario = Scenario(token(1), "V", "XYZ", T+10, 10, 100, "BUY", 5, 99, 100, 1)
    rows = (ev(1, "RESET"), ev(2, "ADD", "a", "BID", 99, 10),
            ev(3, "ADD", "b", "BID", 98, 20), ev(4, "ADD", "c", "ASK", 101, 10),
            ev(5, "ADD", "d", "BID", 99, 20, time=T+30),
            ev(6, "CANCEL", "a", "BID", 99, 10, time=T+40),
            ev(7, "EXECUTE", "d", "BID", 99, 6, time=T+100))
    return scenario, rows


def test_passive_twin_scenarios_credit_cancellation_not_fill() -> None:
    s, rows = queue_inputs()
    r = evaluate_twin(s, rows, as_of_ns=T+200)
    assert r["status"] == "PASSIVE_QUEUE_SENSITIVITY"
    assert r["passive"]["no_cancellation_credit_quantity"] == 0
    assert r["passive"]["cancellation_credit_quantity"] == 5
    assert r["actual_fills_verified"] is False


def test_aggressive_displayed_depth_and_limit() -> None:
    s, rows = queue_inputs()
    s = replace(s, quantity=15, limit_nano=101)
    r = evaluate_twin(s, rows, as_of_ns=T+200)
    assert r["status"] == "DISPLAYED_DEPTH_SCENARIO"
    assert r["aggressive"]["displayed_quantity"] == 10
    assert r["aggressive"]["unfilled_quantity"] == 5
    assert r["aggressive"]["vwap_nano"] == {"numerator": 101, "denominator": 1}


@pytest.mark.parametrize("mode", ["gap", "late_prearrival", "fifo", "reset", "stale"])
def test_execution_twin_abstains_on_faults(mode: str) -> None:
    s, rows = queue_inputs()
    if mode == "gap":
        rows = rows[:-1]+(replace(rows[-1], sequence=8),)
    elif mode == "late_prearrival":
        rows = rows[:4]+(replace(rows[4], event_ns=T+19),)+rows[5:]
    elif mode == "fifo":
        rows = rows[:5]+(ev(6, "EXECUTE", "d", "BID", 99, 6, time=T+40),)
    elif mode == "reset":
        rows = rows[:5]+(ev(6, "RESET", time=T+40),)
    else:
        s = replace(s, max_book_age_ns=1)
    assert evaluate_twin(s, rows, as_of_ns=T+200)["status"].startswith("ABSTAIN")


def plan(offset: int = 0, start: int = T+1000*S) -> dict[str, Any]:
    cases = []
    for n in range(5):
        t = start+n*100*S
        cases.append(asdict(Case(token(100+offset+n), "ABC", token(200+offset+n),
                                 "7"*64, t, t+1, t+2, t+5)))
    return {"schema": "scorpion.institutional-benchmark-plan.v1", "authority": "RESEARCH_ONLY",
            "campaign": token(900+offset), "declared_freeze_ns": start-1,
            "embargo_ns": 10, "data_class": "SYNTHETIC", "target_definition_sha256": "f"*64,
            "baseline": "a"*64, "models": ["a"*64, "b"*64], "cases": cases}


def evidence(p: dict[str, Any]) -> tuple[tuple[Forecast, ...], tuple[Outcome, ...]]:
    forecasts, outcomes = [], []
    for row in p["cases"]:
        c = Case(**row)
        src = stable_hash(("feature", c.identity))
        forecasts.extend((Forecast(c.identity, "a"*64, src, c.decision_ns, 500_000),
                          Forecast(c.identity, "b"*64, src, c.decision_ns, 900_000)))
        outcomes.append(Outcome(c.identity, c.label_event_ns+1,
                                stable_hash(("outcome", c.identity)), 1))
    return tuple(forecasts), tuple(outcomes)


def test_benchmark_exact_equal_group_scores_and_abstention() -> None:
    p = plan()
    fs, os = evidence(p)
    r = evaluate(p, fs, os, as_of_ns=T+2000*S)
    assert r["comparisons"][0]["paired_equal_group_brier_improvement"] == {
        "numerator": 6, "denominator": 25}
    assert r["authorizes_model_promotion"] is False
    r = evaluate(p, fs[:-1], os, as_of_ns=T+2000*S)
    assert r["metrics"][1]["abstained_or_missing"] == 1
    assert r["comparisons"][0]["paired_equal_group_brier_improvement"]["numerator"] == 24
    missing = evaluate(p, fs, os[:-1], as_of_ns=T+2000*S)
    assert missing["metrics"][0]["equal_group_brier"] is None


@pytest.mark.parametrize("mode", ["late", "feature_reuse", "label_reuse",
                                   "future_label", "duplicate"])
def test_benchmark_rejects_contamination(mode: str) -> None:
    p = plan()
    fs, os = evidence(p)
    if mode == "late":
        fs = (replace(fs[0], known_ns=fs[0].known_ns+1), *fs[1:])
    elif mode == "feature_reuse":
        fs = (*fs[:2], replace(fs[2], feature_sha256=fs[0].feature_sha256), *fs[3:])
    elif mode == "label_reuse":
        os = (replace(os[0], source_sha256=fs[0].feature_sha256), *os[1:])
    elif mode == "future_label":
        os = (replace(os[0], known_ns=T+3000*S), *os[1:])
    else:
        fs = (*fs[:-1], fs[0])
    with pytest.raises(ValueError):
        evaluate(p, fs, os, as_of_ns=T+2000*S)


def test_benchmark_freeze_and_embargo_required() -> None:
    p = plan()
    p["declared_freeze_ns"] = p["cases"][0]["feature_start_ns"]
    with pytest.raises(ValueError):
        validate_plan(p)
    p = plan()
    p["cases"][1] = {**p["cases"][0], "identity": token(999)}
    with pytest.raises(ValueError):
        validate_plan(p)


def test_durable_journal_reservation_one_shot_and_tamper() -> None:
    with TemporaryDirectory() as tmp:
        db = Path(tmp)/"assets.db"
        journal.initialize(db)
        a = atlas()
        head = journal.append(db, journal.GENESIS, a)
        with pytest.raises(ValueError):
            journal.append(db, head, a)
        p = plan()
        fs, os = evidence(p)
        outcome = evaluate(p, fs, os, as_of_ns=T+2000*S)
        with pytest.raises(ValueError):
            journal.append(db, head, outcome)
        registered = journal.append(db, head, p)
        with pytest.raises(ValueError):
            journal.append(db, head, p)
        done = journal.append(db, registered, outcome)
        state = journal.verify(db, done)
        assert state["dna_windows"] == state["evaluated_campaigns"] == 1
        with pytest.raises(ValueError):
            journal.append(db, done, outcome)
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE assets SET head=? WHERE seq=1", ("9"*64,))
        with pytest.raises(ValueError):
            journal.verify(db, done)


def test_journal_racing_heads() -> None:
    with TemporaryDirectory() as tmp:
        db = Path(tmp)/"assets.db"
        journal.initialize(db)
        def run(offset: int) -> str:
            try:
                return journal.append(db, journal.GENESIS, plan(offset))
            except ValueError:
                return "refused"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, (0, 1000)))
        assert results.count("refused") == 1


def test_contagion_forward_reverse_and_noncausal() -> None:
    first = tuple(Observation(T+n*S, T+n*S+1, n) for n in range(100))
    second = tuple(Observation(T+(n+1)*S, T+(n+1)*S+1, 2*n) for n in range(100))
    r = analyze((Edge("A", "B", 1),), {"A": first, "B": second}, declared_freeze_ns=T-1,
                split_ns=T+50*S, as_of_ns=T+99*S+2, interval_ns=S, embargo_ns=2*S)
    assert r["edges"][0]["forward"]["holdout_correlation"] == 1.0
    assert r["edges"][0]["diagnostic"] == "REVERSE_ASSOCIATION_NOT_WEAKER"
    assert r["causality_verified"] is False


def test_manifest_entry_points() -> None:
    w, p, q = atlas_inputs()
    r = atlas_manifest({"schema": "scorpion.institutional-evidence-atlas-input.v1",
                        "authority": "RESEARCH_ONLY", "data_class": "SYNTHETIC",
                        "windows": [asdict(i) for i in w], "prints": [asdict(i) for i in p],
                        "quotes": [asdict(i) for i in q], "venue_map": {"TRF": "OFF_EXCHANGE"},
                        "quote_age_ns": 2*S, "report_delay_ns": S}, T+100*S)
    assert r["report_sha256"] == atlas()["report_sha256"]
    s, events = queue_inputs()
    r = twin_manifest({"schema": "scorpion.institutional-execution-twin-input.v1",
                       "authority": "RESEARCH_ONLY", "data_class": "SYNTHETIC",
                       "scenarios": [asdict(s)], "events": [asdict(e) for e in events]}, T+200)
    assert r["rows"][0]["status"] == "PASSIVE_QUEUE_SENSITIVITY"


def test_archive_export_and_neighbors_no_future_reference() -> None:
    with TemporaryDirectory() as tmp:
        db = Path(tmp)/"assets.db"
        journal.initialize(db)
        first = atlas()
        head = journal.append(db, journal.GENESIS, first)
        assert journal.export(db, head, 1)["report_sha256"] == first["report_sha256"]
        assert journal.neighbors(db, head, first, window=token(1), top_k=5)["nearest"] == []
        w, p, q = atlas_inputs()
        shift = 200*S
        second = analyze_windows((replace(w[0], identity=token(10), leakage_group=token(11),
                                          start_ns=w[0].start_ns+shift, end_ns=w[0].end_ns+shift),),
                                 tuple(replace(t, event_ns=t.event_ns+shift,
                                               known_ns=t.known_ns+shift) for t in p),
                                 tuple(replace(t, event_ns=t.event_ns+shift,
                                               known_ns=t.known_ns+shift) for t in q),
                                 venue_map={"TRF": "OFF_EXCHANGE"}, as_of_ns=T+300*S,
                                 quote_age_ns=2*S, report_delay_ns=S, data_class="SYNTHETIC")
        found = journal.neighbors(db, head, second, window=token(10), top_k=5)
        assert found["nearest"][0]["window"] == token(1)
        assert found["nearest"][0]["distance"] == {"numerator": 0, "denominator": 1}
        assert found["predictive_value_verified"] is False


def test_cli_pinned_atlas_and_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib
    import sys

    from scorpion.institutional_intelligence_cli import main
    from scorpion.provenance import canonical_json

    tmp_path.chmod(0o700)
    w, p, q = atlas_inputs()
    manifest = {"schema": "scorpion.institutional-evidence-atlas-input.v1",
                "authority": "RESEARCH_ONLY", "data_class": "SYNTHETIC",
                "windows": [asdict(i) for i in w], "prints": [asdict(i) for i in p],
                "quotes": [asdict(i) for i in q], "venue_map": {"TRF": "OFF_EXCHANGE"},
                "quote_age_ns": 2*S, "report_delay_ns": S}
    path = tmp_path/"input.json"
    raw = canonical_json(manifest).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    db, out = tmp_path/"db.sqlite", tmp_path/"output.json"
    journal.initialize(db)
    base = ["cli", "atlas", "--manifest", str(path), "--manifest-sha256"]
    tail = ["--as-of-ns", str(T+100*S), "--journal", str(db), "--expected-head",
            journal.GENESIS, "--out", str(out)]
    monkeypatch.setattr(sys, "argv", base+["0"*64]+tail)
    assert main() == 1 and not out.exists()
    monkeypatch.setattr(sys, "argv", base+[hashlib.sha256(raw).hexdigest()]+tail)
    assert main() == 0 and out.exists()
    with sqlite3.connect(db) as conn:
        head = conn.execute("SELECT head FROM assets").fetchone()[0]
    assert journal.verify(db, head)["dna_windows"] == 1
    recovered = tmp_path/"recovered.json"
    monkeypatch.setattr(sys, "argv", ["cli", "export", "--journal", str(db), "--expected-head",
                                    head, "--sequence", "1", "--out", str(recovered)])
    assert main() == 0 and recovered.read_bytes() == out.read_bytes()


def test_incomplete_benchmark_consumes_holdout() -> None:
    with TemporaryDirectory() as tmp:
        db = Path(tmp)/"assets.db"
        journal.initialize(db)
        p = plan()
        fs, os = evidence(p)
        head = journal.append(db, journal.GENESIS, p)
        incomplete = evaluate(p, fs, os[:-1], as_of_ns=T+2000*S)
        new_head = journal.append(db, head, incomplete)
        complete = evaluate(p, fs, os, as_of_ns=T+2000*S)
        with pytest.raises(ValueError):
            journal.append(db, new_head, complete)
