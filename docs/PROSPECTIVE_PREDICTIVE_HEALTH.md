# Predictive health: compound failure knowledge, not permissions

The research settlement unit now invokes `predictive-health` after
`predictive-trials`. It enrolls each eligible frozen prediction plan in an
immutable monitoring contract strictly before its registered holdout starts.
It never retroactively enrolls already started holdouts. Missed enrollment is
visible in the evidence inventory. No forecast, strategy or broker path reads
this as an authorization to trade.

After the registration's sealed evidence is available, the monitor calls the
independent predictive scorer, which reconstructs the preregistered model,
causal snapshots, actual post-commit receipts and all opportunity denominators.
Each assessment binds the plan, result digest, receipt commitment, scope,
prediction recipe and prior assessment. It cannot skip an earlier pending
enrollment in that scope. Campaigns are chronological and nonoverlapping.

Health classifications:
* **RESEARCH_QUARANTINE_REVIEW**: direction/execution coverage or observation
  liveness deficit, or even the upper identification bound is negative.
* **RESEARCH_WATCH**: inadequate support, unresolved benefit, nontrivial
  issuance failure or unsuccessful joint replication gates.
* **DESCRIPTIVE_HEALTHY**: all monitored descriptive gates met; continue shadow
  observation, never promote capital.

Stable hashed failure signatures accumulate across models with the same policy
and recipe. Consecutive repeated adverse upper-bound failures require an
independent root-cause review and fresh holdout. Model hashes remain explicit;
this is policy-family monitoring, not a pooled estimate of a single model.

The evidence-room verifies exact plan/result linkage, causal enrollment,
chronology, immutable assessment arithmetic and failure signature counts.
This is descriptive monitoring: no iid session assumption, significance
claim, guaranteed future accuracy or realized fills. A monitor does not
automatically change research or execution logic. Operator-owned promotion
and risk contracts remain unchanged.

Run manually:
```sh
scorpion-compound-ops predictive-health --lake /var/lib/scorpion-research/evidence.sqlite --limit 10
```
