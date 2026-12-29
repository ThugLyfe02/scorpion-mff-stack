from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.compound.ledger import IntegrityError, digest, utc
from scorpion.compound.observatory import compare_campaigns, measurement

T = datetime(2026, 10, 1, tzinfo=UTC)


def campaign(index, *, effect=0.1, coverage=1.0, cross=1.0, acquisition=True, source="a"):
    start = T + timedelta(days=30 * index)
    end = start + timedelta(days=29)
    r = {
        "policy": {"code_hash": "c" * 64, "model": "pinned"},
        "requirements": {"minimum_signals": 1000, "minimum_sessions": 30},
        "verifier_hash": "b" * 64,
        "runtime_policy_hash": source * 64,
        "subscription_hash": "d" * 64,
        "max_pulse_gap_seconds": 90,
        "processing_grace_seconds": 120,
        "interval": [utc(start), utc(end)],
        "settlement_cutoff": utc(end + timedelta(minutes=3)),
    }
    n = 1000
    scored = int(n * coverage)
    missing = n - scored
    report = {
        "interval": r["interval"],
        "settlement_cutoff": r["settlement_cutoff"],
        "policy_hash": digest(r["policy"]),
        "code_hash": r["policy"]["code_hash"],
        "requirements_hash": digest(r["requirements"]),
        "requirements": r["requirements"],
        "verifier_hash": r["verifier_hash"],
        "window_selection": "PROSPECTIVELY_REGISTERED_FIXED_DEADLINE",
        "execution_authority": False,
        "promotion_authority": False,
        "eligible_signals": n,
        "scored": scored,
        "missing": missing,
        "coverage": coverage,
        "paired_improvement": effect if scored else None,
        "worst_case_missing_adjusted_improvement": (effect * scored - 0.75 * missing) / n,
        "gates": {
            "minimum_signals": True,
            "minimum_sessions": True,
            "minimum_coverage": acquisition,
            "no_recorded_feed_interruptions": acquisition,
            "registered_observation_liveness": acquisition,
        },
        "observation_coverage": {"complete": acquisition},
        "execution_evidence": {
            "verified_grids": n,
            "opportunities": n,
            "actual_fill_claim": False,
            "paired_latency": [
                {
                    "style": "CROSS",
                    "fast_ms": 100,
                    "slow_ms": 250,
                    "opportunities": n,
                    "supported": int(n * cross),
                    "coverage": cross,
                }
            ],
        },
    }
    return str(index), f"proof-{index}", r, report


def test_nonoverlapping_worst_case_ranges_flag_review_not_promotion():
    old, new = campaign(0, effect=0.12), campaign(1, effect=-0.02)
    result = compare_campaigns([new, old])
    row = result["cohorts"][0]["transitions"][0]
    assert row["status"] == "COMPARATOR_DETERIORATION_REVIEW"
    assert row["prior_lower_minus_current_upper"] == pytest.approx(0.14)
    assert row["automatic_promotion"] is False
    assert result["promotion_authority"] is False


def test_missingness_precedes_alpha_claim_and_bounds_explicit():
    a, b = campaign(0), campaign(1, effect=0.1, coverage=0.8, acquisition=False)
    result = compare_campaigns([a, b])
    cohort = result["cohorts"][0]
    assert cohort["transitions"][0]["status"] == "ACQUISITION_OR_EXECUTION_COVERAGE_REVIEW"
    assert cohort["campaigns"][1]["missing_adjusted_identification_range"] == pytest.approx(
        [-0.07, 0.13]
    )


def test_different_scope_never_combined_or_cherry_picked():
    result = compare_campaigns([campaign(0), campaign(1, source="e")])
    assert len(result["cohorts"]) == 2
    assert all(not c["transitions"] for c in result["cohorts"])


def test_latency_support_loss_review_even_with_same_directional_score():
    row = compare_campaigns([campaign(0), campaign(1, cross=0.5)])["cohorts"][0]["transitions"][0]
    assert row["status"] == "ACQUISITION_OR_EXECUTION_COVERAGE_REVIEW"


def test_report_policy_denominator_or_bounds_fabrication_rejected():
    _, _, reg, report = campaign(0)
    for key, bad in [
        ("policy_hash", "x"),
        ("coverage", 0.9),
        ("worst_case_missing_adjusted_improvement", 0.11),
        ("scored", 999),
    ]:
        changed = deepcopy(report)
        changed[key] = bad
        with pytest.raises(IntegrityError):
            measurement(reg, changed)


def test_retrospective_reports_and_overlapping_windows_refused():
    first, second = campaign(0), campaign(1)
    second[2]["interval"][0] = first[2]["interval"][0]
    second[3]["interval"] = second[2]["interval"]
    with pytest.raises(IntegrityError, match="overlapping"):
        compare_campaigns([first, second])
    first[3]["window_selection"] = "OPERATOR_SELECTED_REVIEW"
    with pytest.raises(IntegrityError, match="linked"):
        compare_campaigns([first])
