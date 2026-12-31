# Matched institutional model audit and failure topology

This private research layer audits supplied probabilistic forecasts. It
does not run or modify model binaries, certify a causal feature effect,
predict returns, authorize a trade, or choose a live strategy.

## Registration

Use the existing pinned-manifest institutional_memory_cli and journal.
Register a `scorpion.model-audit-plan.v1` manifest with authority
RESEARCH_ONLY, the full existing benchmark plan (including baseline,
sorted model revision roster, all case identities and declared clocks),
full_model, ablations (sorted by model revision), minimum_coverage_ppm,
minimum_gain_ppm, confidence_thresholds_ppm (one to five sorted unique
thresholds above 0.5), maximum_confident_error_ppm, and
maximum_calibration_gap_ppm.

Each ablation declares model, removed_component_sha256 and
declared_build_sha256. Those digests are **declarations**, not a trusted
build attestation. Neither the implementation nor the journal verifies
that exactly one feature was removed or all training parameters held
constant. The scope includes all model/build revisions and threshold
rules; a revised model or definition is a new claim. At least one
ablation and at most eight total models are supported by the benchmark.

The registration must be at the benchmark's declared freeze, before
the outcome; the existing journal rejects reuse of case identities,
overlapping evidence intervals, duplicate campaigns and report-only
finalization bypass. For a repeat claim, the additional scope check
requires nonoverlapping entire campaign windows and disjoint declared
dependence groups. A locally declared freeze is not independent
timestamp evidence.

## Finalize once

Submit `scorpion.model-audit-finalize-input.v1`, authority RESEARCH_ONLY,
audit_plan_sha256 and evidence (forecasts and outcomes). The system
recomputes the original frozen benchmark using the complete roster of
model/case IDs, decision timestamps and outcome availability. It
calculates:

- Matched ablation Brier comparisons on identical labeled cases,
  equal-weighting declared dependence groups. Positive gain means that
  the full model outperformed the declared ablation. Worst group gain
  and number of groups favoring the ablation remain visible.
- Five fixed probability bins with descriptive calibration gaps;
  occupied bins without five distinct groups cannot silently disappear.
  Missing forecasts use 0.5 for unconditional Brier comparisons and
  are excluded from the probability-bucket calibration denominator.
  Both the missing count and original case count remain available.
- Fixed confidence-threshold conditional error and coverage of all
  cases; insufficient support produces an explicit flag rather than a
  zero error rate. The conditional rates do not estimate independence.
- Overlap of groups where both nonbaseline model revisions underperform
  (negative paired group gain), including the shared-failure Jaccard
  ratio. A zero union yields no Jaccard score, not artificial
  diversification. Neutral missing forecasts still contribute to
  unconditional failure comparisons. These are descriptive overlaps,
  not a portfolio correlation model or a common causal mechanism.

Incomplete labels block aggregate scores. Missing baseline or full
forecast coverage and incomplete paired ablation coverage prevent
threshold clearance. Full-model calibration flags and gain thresholds
determine review status; ablation sign and challenger reliability
remain diagnostics. No automatic selection of confidence cutoff or
post-hoc bin definition is performed. The journal replays the raw
evidence at every scan, checks it against the exact result, and
finalizes each registered audit once even if its result failed.

## Re-examination history

Submit `scorpion.model-audit-history-input.v1`, authority RESEARCH_ONLY
and claim_sha256. Every registered matching claim, including unresolved
campaigns, stays visible. Following a failed audit, two consecutive
passing campaigns of the same scope can produce REEXAMINATION_REVIEW_ONLY.
Their declared freeze clocks must follow the failure and each preceding
qualification result; a previously frozen experiment cannot count as
fresh. The journal separately enforces nonoverlap and group disjointness.
No unresolved historic campaign may remain. This is a review signal for
the exact previously failed model, not automated reactivation, model
repair, or promotion. It cannot establish actual market regime changes.

## Research follow-up advisory

Submit `scorpion.model-audit-opportunity-input.v1`, authority RESEARCH_ONLY,
tasks (each audit_plan_sha256, declared_cost_microusd), and
declared_budget_microusd. The query uses only finalized audits in a
verified journal snapshot. It ranks distinct unresolved top-level audit
flags per declared USD, packs at most one task per claim within the cost
budget and reports deferred tasks. This deterministic greedy heuristic
is not a validated information-gain estimator, compute invoice,
optimally allocated research budget, or expected financial return.
It cannot spend funds or erase a prior audit.

The history and opportunity queries do not mutate the journal. All
inputs remain private; no live data, trading permission, external
publication, model training or capital exposure is granted.

## Tests

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_model_audit.py -v
```
