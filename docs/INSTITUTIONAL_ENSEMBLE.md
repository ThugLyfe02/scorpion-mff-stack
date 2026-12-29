# Institutional ensemble qualification

Research-only extension of the private institutional memory journal. The purpose is to
test whether a *predeclared* collection of forecast models provides incremental probability
accuracy without hiding abstentions, fragile components or stale upstream evidence.

## Lifecycle

1. Complete the model-audit wrapper for each intended member. Parent full-model identity,
   target, baseline and data class must match. At registration the parent must be the latest
   matching audit, complete, within the frozen evidence-age bound, and meet audit thresholds.
   Other unresolved audits in the same scope block admission. All times are declared; a
   separate trusted witness is necessary for prospective proof.
2. Register `scorpion.ensemble-plan.v1` with the memory CLI, an externally retained expected
   journal head and the benchmark freeze time. The inner benchmark roster consists of
   baseline plus all members (two to seven). Member entries carry model digest, positive
   integer weight in ppm, and parent audit plan digest. Weights total exactly one million.
   Freeze maximum disagreement, minimum coverage/gain, maximum group regret, outage regret,
   inversion regret (all ppm), and evidence maximum age in ns.
3. Register new case/source identities with nonoverlapping feature/label/embargo intervals.
   Existing journal checks apply across research wrappers. The same claim cannot register
   another cohort until its preceding result is durable and the new freeze is later.
4. Submit `scorpion.ensemble-finalize-input.v1` with research authority, ensemble plan digest,
   and forecasts/outcomes, once all label horizons elapse. Missing outcomes suppress all
   aggregate scores; a finalized incomplete campaign is still consumed. The result is
   recomputed from evidence during journal verification. Raw benchmark submission cannot
   bypass the wrapper.
5. Query `scorpion.ensemble-history-input.v1` with research authority and claim digest,
   an expected journal head and an as-of time. The current result must meet thresholds,
   remain fresh and retain current qualifying parent lineage. Superseded, stale, failed
   or unresolved model audits cause revalidation rather than silent reuse.

## Mathematics and diagnostics

For a complete member roster with probability spread no larger than the frozen cap,
the ensemble is the exact rational weighted mean. Otherwise it abstains, scored as 0.5.
All original models use the same 0.5 missing-forecast policy. No row is dropped.
The report averages Brier loss per declared leakage group and then equally across groups.
It compares the ensemble to each member and baseline on identical cases; the baseline
requires the specified gain, each member requires nonnegative gain, and each comparison
must respect the worst-group regret cap. Minimum five distinct groups are required for
reported aggregate or stratum scores. Minimum overall accepted fraction and member/baseline
coverage are separate gates.

Disagreement, missing-member and accepted strata are separately reported even if sparse;
unsupported strata carry null metrics rather than fabricated precision. A synthetic
whole-cohort member outage produces neutral abstention on all rows. Each member's
synthetic probability inversion is run through the same frozen rule. The stress
reports compare against the normal ensemble, with per-group downside gates. These are
forecast perturbations, not simulated execution, counterparty identification or a market
world model. They measure resilience of the specified scoring policy only.

A stable claim digest binds the member identities/weights, target, baseline, data class,
embargo, and thresholds. Refreshed parent references do not change that claim. Every
plan/result retains exact parent hashes and source evidence lineage. The journal rejects
declared group reuse for repeat claims, duplicate sources and overlapping windows.

## Limits

No automatic weight fitting, training, live model invocation, economic P&L or capital
authorization. A threshold pass is descriptive, not calibrated confidence or statistical
significance. Evidence identities and timestamps are declared, and no source authenticity,
causal composition effect or actual independent observations are verified. Parent audit
renewal requires a new ensemble campaign rather than automatic promotion. The fixed
zero-threshold member comparison is intentionally conservative; statistical uncertainty,
cost-aware execution, fully independent witness and licensed prospective market data
remain external qualification work.
