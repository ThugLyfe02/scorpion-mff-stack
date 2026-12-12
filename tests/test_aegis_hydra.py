from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.aegis_hydra import Answer, Challenge, Submission, answer_commitment, evaluate_hydra


def test_hydra_preserves_clean_controls_and_refuses_reused_oracle():
    t = datetime(2026, 11, 23, tzinfo=UTC)
    a, b = Answer("a"*64, "1"*64, ()), Answer("b"*64, "2"*64, ("LEAK",))
    cases = tuple(Challenge(v.identity, "clock", answer_commitment(v)) for v in (a, b))
    old, new = "c"*64, "d"*64
    submissions = (
        Submission(old, a.identity, ("LEAK",), t),
        Submission(old, b.identity, (), t),
        Submission(new, a.identity, (), t),
        Submission(new, b.identity, ("LEAK",), t),
    )
    args = dict(revisions=(old, new), incumbent=old, development_ids=(),
                frozen=t, deadline=t+timedelta(hours=1), revealed=t+timedelta(hours=2),
                as_of=t+timedelta(hours=3))
    report = evaluate_hydra(cases, (a, b), submissions, **args)
    assert report.review_candidates == (new,)
    assert report.scores[0].clean_false_alarms == 1
    assert not report.authorizes_promotion and not report.verifies_holdout_secrecy
    assert evaluate_hydra(cases, (a, b), submissions[:-1], **args).review_candidates == ()
    with pytest.raises(ValueError, match="development challenge"):
        evaluate_hydra(cases, (a, b), submissions, **(args | {"development_ids": (a.identity,)}))
    with pytest.raises(ValueError, match="commitment mismatch"):
        evaluate_hydra(cases, (a, replace(b, findings=("OTHER",))), submissions, **args)
