# Capital-cost qualification, replay observatory and economic evidence graph

Research only. These modules unify evidence already admitted through the private
asset journal. They do not route orders, verify real portfolio drawdown or certify
capital preservation, market impact, statistical tail risk or profitability.

## Precommitted capital-cost review

Register `scorpion.capital-qualification-policy.v1` through the memory CLI
after registering execution and regret plans, before their observations or
first decisions. Policy fields:

* model revision digest, account pin and declared data class;
* frozen ns, cutoff ns, sorted list of 1–8 regret plan digests;
* a separate witness public key;
* fee multiplier ppm (1,000,000 = unchanged), filled impact ppm and unfilled
  adverse shock ppm, upper tail mass ppm, maximum tail/single/cohort-mean
  cost ppm, and minimum fill ppm.

A policy includes every unobserved and unused execution parent already
registered in the matching declared scope. If a parent lacks a regret plan, or
is omitted, registration fails. Newly registered parents are not implicitly
qualified by an older policy. The parent cannot be used by another capital
review. The frozen clock precedes all decisions and the cutoff follows all
terminal horizons. The witness key differs from the four existing execution
review keys; CLI replay also checks against both capture keys.

After the regret result has been archived, use
`scorpion.capital-replay-preview-input.v1` with capital policy digest, regret
plan digest, original capture roster and reviewed ns. The CLI reruns the
original regret derivation at its original replay clock, comparing the entire
canonical result with the archived report. The compact receipt binds the
capital policy, regret plan/report, parent report, and capture head/report
commitment. It contains no raw market observations. Sign the receipt with
the witness key using the domain in `signing_bytes`; submit the same manifest
as `scorpion.capital-replay-finalize-input.v1` plus signature. Both preview and
finalization re-read original capture; finalization verifies the signature and
appends the witness once. The journal scans verify commitment and signature,
not raw external files. Independent key custody and source authenticity remain
external requirements. Capture paths are not persisted.

At or after the cutoff, submit `scorpion.capital-qualification-finalize-input.v1`
with policy digest. Every required archived regret result and witness must have
been reviewed by the cutoff. A late result cannot retroactively repair failure,
and finalization is one-shot even when evidence is incomplete. History is
retained. This is an observation/qualification protocol, not a continuous
capture worker.

## Deterministic downside stress

The prior regret report yields declared cost per requested decision notional.
For each case, let x be filled quantity / requested quantity. Add:

* declared fee component times (fee multiplier minus one);
* filled impact surcharge ppm times x;
* unfilled adverse terminal shock ppm times (1-x).

The resulting stressed cost is floored at zero for downside reporting, so
favorable cases cannot offset unfavorable ones. Report worst individual
downside cost, worst equal-case cohort mean and the exact fractional upper tail
mean across cases. The latter averages the greatest losses with a precommitted
mass, including a fractional boundary case. It is not a probabilistic CVaR
estimate or guarantee. All quantities remain normalized ppm, not dollar losses.
No cross-case monetary aggregation or claim of capital protection is made.
Missing evidence or fewer than five complete cases suppress aggregate metrics.
Unqualified parent economics and fill-floor breaches block qualification even
when descriptive cost arithmetic is available. Threshold passage is review-only.

## Economic evidence graph

Use `scorpion.economic-graph-input.v1` with model revision digest, account pin,
data class, expected journal head, and as-of clock. Derive typed, deterministic
nodes and edges from the verified journal read snapshot:

* model declaration, execution plan, signed observation, execution report;
* regret plan/report, capture snapshot/head/report;
* capital policy, replay witness and result;
* predictive learning, model audit and ensemble plan/report nodes where a
  declared model digest matches.

The prediction links are explicitly `SHARES_DECLARED_MODEL_DIGEST_ONLY`, not
proof that a model was deployed, that a forecast caused an execution, or that
evidence populations overlap. The graph retains unresolved and failed nodes.
Typed IDs prevent a digest used in different roles from conflating nodes.
Capture snapshots may recur across campaigns; they are not independent samples.
The final graph is a deterministic read-only artifact pinned to its journal
head and clock. No automatic model promotion, spending or orders are authorized.
