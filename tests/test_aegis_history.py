import hashlib
from datetime import UTC, date, timedelta
from zipfile import ZipFile

import pytest

from scorpion.aegis_history import _verified_zip, audit_archive, audit_corpus, historical_screen
from scorpion.session_calendar import session_hours


def test_archive_admission_and_path_refusal(tmp_path):
    p = tmp_path / "research.zip"
    member = "scorpion_research/edge_study/oos1/results.md"
    with ZipFile(p, "w") as z:
        z.writestr(member, "failed experiment")
    pin = hashlib.sha256(p.read_bytes()).hexdigest()
    report = audit_archive(p, pin)
    assert report.research_result_reports == 1
    assert not report.holdout_eligible and not report.authorizes_orders
    with pytest.raises(ValueError, match="pin mismatch"):
        audit_archive(p, "0"*64)
    with ZipFile(p, "a") as z:
        z.writestr("scorpion_research/../escape", "unsafe")
    with pytest.raises(ValueError, match="unsafe"):
        audit_archive(p, hashlib.sha256(p.read_bytes()).hexdigest())


def test_historical_real_schema_abstains_and_preserves_missing_minutes(tmp_path):
    start, end = date(2026, 3, 2), date(2026, 3, 31)
    rows = ["symbol,open,high,low,close,volume,ts_event"]
    sessions = 0
    for i in range((end-start).days+1):
        hours = session_hours(start+timedelta(days=i))
        if hours is None:
            continue
        sessions += 1
        opening, closing = (v.astimezone(UTC) for v in hours)
        for j in range(int((closing-opening).total_seconds()/60)):
            if sessions == 3 and j == 5:
                continue
            stamp = (opening+timedelta(minutes=j)).strftime("%Y-%m-%d %H:%M:00.000000000Z")
            rows.append("TEST,100,101,99,100.5,10,"+stamp)
    p = tmp_path / "bars.zip"
    with ZipFile(p, "w") as z:
        z.writestr("scorpion_research/edge_study/stk_1m_split/csv/stk_1m_2026-03.csv",
                   "\n".join(rows))
    report = historical_screen(p, hashlib.sha256(p.read_bytes()).hexdigest(), "TEST",
                               start, end, assumed_spread_bps=5, candidates=32)
    assert report.complete_sessions == sessions-1
    assert report.observed_minutes == report.expected_minutes-1
    assert report.tape[1:3] == (None, None)
    assert report.screening.status == "ABSTAIN"
    assert not report.holdout_eligible and not report.authorizes_promotion


def test_verified_zip_reads_snapshot_not_mutable_original(tmp_path):
    p = tmp_path / "research.zip"
    member = "scorpion_research/edge_study/oos1/results.md"
    with ZipFile(p, "w") as z:
        z.writestr(member, "original")
    pin = hashlib.sha256(p.read_bytes()).hexdigest()
    with _verified_zip(p, pin) as archive:
        with ZipFile(p, "w") as changed:
            changed.writestr(member, "modified")
        assert archive.read(member) == b"original"
    with pytest.raises(ValueError, match="pin mismatch"):
        audit_archive(p, pin)


def test_corpus_rebuild_preserves_overlap_and_conflicts(tmp_path):
    sources = []
    member = "scorpion_research/edge_study/oos1/results.md"
    shared = "scorpion_research/shared.txt"
    for i in range(2):
        p = tmp_path / f"research-{i}.zip"
        with ZipFile(p, "w") as z:
            z.writestr(member, str(i))
            z.writestr(shared, "same")
        sources.append((p, hashlib.sha256(p.read_bytes()).hexdigest()))
    report = audit_corpus(tuple(sources))
    assert report.member_occurrences == 4
    assert report.unique_member_contents == 3
    assert report.changed_member_paths == (member,)
    assert report == audit_corpus(tuple(reversed(sources)))
    assert not report.holdout_eligible and not report.authorizes_orders
    with pytest.raises(ValueError, match="duplicate archive"):
        audit_corpus((sources[0], sources[0]))
