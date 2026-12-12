from datetime import UTC, datetime

import pytest

from scorpion.aegis_evidence import GENESIS, record_attempt, search_attempts


def test_failed_attempt_is_retained_and_rollback_detected(tmp_path):
    path = tmp_path / "failure.json"
    head = record_attempt(
        plan=tmp_path / "missing", plan_pin="a"*64, tape=tmp_path / "missing-tape",
        tape_pin="b"*64, as_of=datetime(2026, 11, 25, tzinfo=UTC),
        previous=GENESIS, output=path,
    )
    found = search_attempts((path,), head=head, query="ATTEMPT_FAILED")
    assert len(found) == 1 and found[0].report_sha256 is None
    assert not found[0].authorizes_orders
    with pytest.raises(ValueError, match="head mismatch"):
        search_attempts((), head=head, query="")
    with pytest.raises(FileExistsError):
        record_attempt(
            plan=tmp_path / "missing", plan_pin="a"*64, tape=tmp_path / "missing-tape",
            tape_pin="b"*64, as_of=datetime(2026, 11, 25, tzinfo=UTC),
            previous=GENESIS, output=path,
        )
