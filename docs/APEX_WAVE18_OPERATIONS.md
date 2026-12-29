# Wave XVIII — receipt-time regime transitions and observed resource profiles

## Receipt-time transition research

Use Wave XI's `transitions` command or a Wave XV/XVI sealed research-agent
task with mode transitions. The input has the standard native plan, segments,
records, capture_claim, native_policy, size, policies, plus transition,
seal, and review. The transition policy freezes chronological sessions,
baseline/candidates, lookback_ns, grid_steps (2–64), direction_ppm,
range_ppm, max_transition_gap_ns, clip_cents and minimum_group.
The custodian signs stable_hash((stable_hash(plan), runner.policy_sha256,
native_policy, transition_policy)) under apex-transition-seal before the
earliest feature window. The independent researcher signs the family,
capture, runner and integrity digests under apex-transition-review after
the final session.

For each signal, use the matching active dated full-size NQ (QQQ) or ES (SPY)
book. Every fixed-grid midpoint is strictly before modeled receipt cutoff,
subject to admitted segment coverage, maximum quote age and maximum quote
gap; very large lookbacks abstain. No synthetic continuous series, future
ticks, or equal-clock quotes enter the numeric feature. Whole-segment
admission can conservatively invalidate a feature due to subsequent quality
defects; this is retrospective receipt-causal arithmetic, not a production
streaming feature or proof of actual availability. The first/last midpoint
direction and sampled range are exact rational ppm; they are not volatility
forecasts. The signed timestamps are not independent clock authentication.

Transitions are between consecutive distinct receipt times for each
underlying. Explicitly distinguish first observation, stale gap, unknown
regime, contract roll and receipt-time ties. No interpolation or fabricated
labels. Every signal contributes to one transition bucket per candidate,
delay and stress cell. Audited candidate/baseline contrasts require the same
dated instrument and initial quantity, with marks within the declared
session. Missing observations contribute the full clipped uncertainty
range. Small groups are flagged. This is descriptive finite-roster analysis,
not statistical significance, causal regime alpha, or policy selection.

## Observed elapsed-time research resource profiles

Wave XVI now supports `resources`, with an existing bundle and journal,
history (signed bundles), and resource_policy (minimum_distinct_inputs,
quantile_bps). It validates the chain and current journal as before, then
uses anchored completed-minus-started wall-clock duration. Repeated exact
mode/input hashes use their maximum observed duration instead of inflating
the count. Reports preserve failure, unresolved reservation and clock
resolution counts. Rank eligible pending tasks by declared uncertainty
divided by historical nearest-rank elapsed quantile only for adequately
sampled modes without these blockers; unranked tasks remain explicit.
The report never changes the sealed scheduler or reserves work.

The clock is not independently authenticated, durations mix host and
workload effects, and the quantile is descriptive, not a forecast or SLA.
No CPU, GPU, cloud-cost or value-of-information estimate is claimed.
Historical sample representativeness and complete global registration are
not verified. No live or paper orders, data acquisition or autonomous
strategy promotion occur in these workflows.
