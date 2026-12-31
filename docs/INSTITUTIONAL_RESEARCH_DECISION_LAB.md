# Institutional research decision laboratory

Private offline diagnostics, integrated into the existing memory and capture
CLI. No order, spending, training, promotion, or data release authority.

## Research allocation advisory and strategy fragility

Use the private pinned manifest workflow in
`python -m scorpion.institutional_memory_cli` with schema
`scorpion.research-allocation-input.v1`, authority `RESEARCH_ONLY`,
`maximum_advisory_cost_microusd`, and `proposals`. Each proposal is
an entire `scorpion.research-portfolio-reservation.v1` manifest; the freeze
must equal the CLI clock. The roster is bounded to 32 distinct claims.
The report is generated from a verified journal snapshot and never spends or
reserves resources. A later reservation must independently pass CAS admission.

* Group Brier gains are recomputed using the original frozen forecasts and
  labels; missing predictions are scored at the frozen neutral value. Costs
  and dispositions are retained even for failed campaigns.
* All historical cohorts enter the diagnostic. Missing labels suppress
  pooled summaries. Unsettled, unbudgeted, low-coverage, nonpassing,
  scope-drifted, reused-group, zero-cost, or nonpositive worst-group or
  worst-cohort histories cannot receive a recommendation.
* A proposed claim requires at least three historical cohorts and fresh
  declared groups, and its reservation must pass existing journal constraints
  including cooldown, evidence intervals, policy, claim rules and budget.
* The score is worst historical cohort gain divided by the greater of the
  highest historical declared cost and proposed declared cost. This is a
  descriptive heuristic, not a confidence bound or expected future return.
  Proposals must share context, baseline, target, recipe set, evidence class
  and learning rules. Distinct historical candidate cohorts are not matched
  head-to-head evidence.
* Greedy deterministic selection must satisfy the combined simulated journal
  admission, advisory ceiling, and portfolio remainder. Rejected scratch
  states are discarded. Fresh or fragile claims require separate operator
  review; no automatic exploration or dispatch is attempted.

## Counterfactual execution delay stress

Use `python -m scorpion.institutional_compounding_cli` with schema
`scorpion.execution-delay-stress-input.v1`, authority `RESEARCH_ONLY`,
`capture` (ordinary pinned CaptureSource manifest) and `plan`
(`scorpion.execution-delay-stress-plan.v1` with authority, declared freeze,
baseline delay, sorted unique delay grid, mode, and 5–32 full Scenario records).
Each original scenario uses the baseline delay. Variants retain instrument,
stream, side, price, quantity, fee and wait duration. Each case's longest
horizon must elapse and be disjoint from every other case.

The capture archive is verified in one SQLite snapshot. Each scenario and
delay uses the existing twin replay, with knowledge time constrained by
review availability. The grid is bounded to eight delays and two million
event visits. Derivation hashes and paired case counts are included. A
single missing comparison suppresses all grid aggregates.

For passive replay, the change envelope compares the same hypothetical
cancellation-credit assumptions against their respective baseline; it is
not a statistical confidence interval, an actual fill bound, causal effect,
or estimate of impact. Aggressive displayed depth is hypothetical availability,
not proof of an actual order filling. Plans are prospectively shaped rather
than independently timestamped.

## Verification

Executable smoke checks use ephemeral signing keys, private journals and
synthetic evidence. On Python 3.13:

```sh
PYTHONPATH=src python -m unittest discover -s tests -p 'test_institutional_research_allocation.py' -v
PYTHONPATH=src python -m unittest discover -s tests -p 'test_institutional_execution_stress.py' -v
```

The checks cover genuine journal registration, signed settlement, budget and
combined admission, negative groups hidden by a positive mean, missing and
unsettled history, stale checkpoints, signed capture replay, mode mismatch,
and overlapping or unelapsed scenarios. Real value measurement still requires
approved exchange entitlements, independent resource and source verification,
supervised paper fills, and an operating capture host.
