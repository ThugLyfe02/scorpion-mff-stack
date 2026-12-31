from scorpion.compound import research_lineage as lineage


def attempt(identity, family, holdout, training, start, end):
    return {
        "score_id": identity,
        "family": family,
        "holdout_registration": holdout,
        "training_registration": training,
        "interval": [start, end],
    }


def test_shared_holdout_and_cross_family_market_overlap_never_independent():
    rows = [
        attempt("a", "execution", "h1", "t", "2026-10-01", "2026-10-08"),
        attempt("b", "prediction", "h1", "t", "2026-10-01", "2026-10-08"),
        attempt("c", "genome", "h2", "h1", "2026-10-07", "2026-10-10"),
        attempt("d", "execution", "h3", "h2", "2026-10-10", "2026-10-15"),
    ]
    result = lineage.assessments(rows)
    assert result[1]["disposition"] == "SHARED_HOLDOUT_REVIEW"
    assert result[1]["prior_shared_holdout_scores"] == ["a"]
    assert result[2]["prior_overlapping_window_scores"] == ["a", "b"]
    assert result[2]["prior_holdout_reused_as_training"] == ["a", "b"]
    assert result[3]["disposition"] == "NO_PRIOR_HOLDOUT_OVERLAP_OBSERVED"
    assert all(x["independence_claim"] is False and x["promotion_authority"] is False for x in result)
