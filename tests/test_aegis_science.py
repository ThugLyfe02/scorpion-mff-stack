from dataclasses import replace
from datetime import UTC, datetime, timedelta

from scorpion.aegis_mirage import run_mirage
from scorpion.aegis_science import ROLES, Claim, Evidence, tribunal


def test_mirage_detects_broken_validator_and_false_positives():
    result = run_mirage()
    assert result.passed and len(result.cases) == 6
    assert result == run_mirage()
    assert not run_mirage(lambda claim, now: ()).passed
    assert run_mirage(lambda claim, now: ("TEMPORAL_LEAKAGE",)).unexpected_findings > 0
    assert not result.authorizes_orders


def test_tribunal_never_promotes_and_detects_role_collision():
    now = datetime(2026, 11, 24, 15, tzinfo=UTC)
    evidence = Evidence("a"*64, "SIMULATED", now, now, now, now+timedelta(days=1))
    claim = Claim("agent", "DISCOVERY", "b"*64, "family", now,
                  now+timedelta(hours=1), ("assumption",), ("falsifier",), (evidence,), ())
    claims = tuple(replace(claim, role=role, agent=role) for role in sorted(ROLES))
    report = tribunal(claims, as_of=now)
    assert report.status == "REVIEW_REQUIRED" and not report.authorizes_promotion
    assert tribunal(tuple(reversed(claims)), as_of=now) == report
    collision = tuple(replace(c, agent="same") for c in claims)
    assert "ROLE_COLLISION" in tribunal(collision, as_of=now).blockers
