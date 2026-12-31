# Institutional intelligence assets — private research reference implementation

This layer extends the institutional observatory with cumulative, bounded
behavioral memory and separately qualified research hypotheses. Existing raw
data normalization, entitlement and coverage limitations remain. No broker
connectivity, trading authority, automatic trading, market-data purchases,
or public distribution is added.

## Market DNA and impact/recovery atlas

institutional_evidence_atlas consumes normalized Print and Quote records
from institutional_flow and declared Window records. Prices are fixed
nanounits; clocks are integer nanoseconds. Window identity and leakage group
are opaque 32-hex identifiers. Data class distinguishes synthetic from
declared historical/prospective evidence; none proves source authenticity.

Every window closes at its knowledge cutoff; later trade revisions cannot
contaminate the feature. Reuse the observatory's conservative quote-test
classification. Fixed fingerprints include classified share, observed
off-exchange share, estimated signed share, bounds for unknown volume,
venue counts and nearest-rank size/receipt/inter-arrival quantiles. No
fund identity or parent order is attached.

Outcomes use later cutoffs 1, 5 and 60 seconds after window end.
Latest eligible quotes respect event and knowledge clocks; stale, crossed,
locked and conflicting quotes are unavailable, not zero returns.
Compute observed midpoint markouts, signed followthrough only with at
least 80% classified volume and nonzero estimated direction, and recovery
toward the start-of-window midpoint. These are descriptive markouts,
not causal impact, returns, fill estimates or trading signals. Bps use
floored integer division. Complete cohorts need five distinct declared
groups before aggregate quantiles are released. Groups do not prove
independence. Windows and outcome horizons must be disjoint by instrument
and leakage group, and each horizon must have elapsed. Event-time range
indexing and bounded rosters constrain workloads.

## Independent execution twin

institutional_execution_twin consumes existing normalized BookEvent records.
Scenario has fixed decision, latency, wait, side, quantity, limit, maximum
book age and fees. Declared arrival is decision + latency. Book replay is
sequence-checked, starts from declared empty RESET and requires a fresh
uncrossed book. Ambiguous timestamps, late pre-arrival messages, resets,
and broken visible FIFO abstain rather than invent fills.

Marketable scenario: consume visible opposing levels only up to limit and
quantity; return displayed quantity, VWAP, hypothetical fee and remainder.
Passive scenario: existing same-price displayed level, tail insertion,
compare zero cancellation credit and credit of known original ahead
cancellations, consume only observed same-price execution events. Reject if
limit becomes marketable or book incomplete/crossed. Price touches and
disappearing size are not fills. The historical book is exogenous and
unmodified; hypothetical orders would alter it. These quantities are
sensitivity scenarios, not rigorous physical bounds or verified fills.
No hidden liquidity, endogenous impact, exchange-specific queue priority,
broker delays or adverse selection probability inferred. This is a reference
implementation, not a high-frequency latency claim.

## Cross-asset contagion atlas

institutional_contagion_atlas accepts a fixed non-self edge roster, lag
steps, epoch-aligned normalized observations, declared freeze, split,
embargo and evaluation time. Existing lag_diagnostic applies purged
fit/holdout timing, rejects late features and excludes missing observations.
Fixed positive lag is evaluated in both directions as a reverse association
control. Diagnostic records incomplete data, sign instability, or reverse
association as strong as forward. No lag optimization, causal DAG,
multiple-comparison significance or profitable propagation claim.
Series transformations, corporate actions and currency reconciliation
remain operator responsibility.

## Institutional probability benchmark

institutional_benchmark has separate plan, forecast and outcome sources.
Plan freezes model revision digests, baseline, target-definition digest,
case identity, declared feature recipe digest, feature/decision/outcome
clocks and embargo. It deliberately does not require future feature data
hashes at registration; they belong only in forecasts and outcomes.
Register before evaluation. Clocks are declared, not trusted timestamps.

Forecasts bind actual declared feature hash, model revision and case; all
models for a case must share identical feature evidence. Duplicate feature
evidence across cases and reused outcomes rejected. Predictions must be
available no later than decision. Neutral 0.5 probability for absent or
explicitly abstaining forecasts is fixed, and coverage disclosed. Missing
outcomes suppress aggregate score instead of silently omitting cases.
Brier scoring uses exact integer/rational arithmetic, equal weight per
declared leakage group, minimum five groups. Pairwise improvement over
baseline, better/worse group counts and descriptive calibration bins.
No statistical confidence, model-promotion authority or verified alpha.

## Persistent retrieval and campaign registry

institutional_asset_journal uses private SQLite rollback journal, hash-linked
canonical payloads, compare-and-append under BEGIN IMMEDIATE, storage bounds,
and replay verification against an externally retained expected head.
No implicit reset. Cross-entry declared identity, source and overlapping
feature/outcome interval rejection by instrument and leakage group.
Register each plan before result; even incomplete results consume the
one-shot holdout. Actual feature/outcome evidence reserved on evaluation.
Journal ordering proves stored submission order relative to retained head,
not absolute time. Independent attestations and head custody necessary.
Relabeled instrument, invented identity, separate journal or unpinned
rollback outside protection. Prior market_frontier_registry is separate;
do not assume uniqueness across databases.

Private export recovers exact payload after failed publication.
DNA neighbors queries a separately byte-pinned atlas report and window.
Fixed L1 distance on three known normalized ratios; same instrument and data
class, distinct leakage group, reference report declared known before target
feature window, reference outcomes elapsed, no target source reuse.
Rank without outcome data, then expose prior markouts privately. This is
retrospective analog lookup, not trained similarity or predictive validation.

## Operator commands

Use private 0700 directory and restrictive 0600 input files.
Run python -m scorpion.institutional_intelligence_cli --help.
All CLI input is byte-pinned; reports private. Commands:

- init --journal PATH returns genesis head.
- atlas --manifest FILE --manifest-sha256 HASH --as-of-ns NS --journal PATH
  --expected-head HEAD --out FILE computes and appends atlas.
- register --plan FILE --plan-sha256 HASH --journal PATH --expected-head HEAD
  reserves campaign prior to declared feature interval.
- benchmark --plan FILE --plan-sha256 HASH --forecasts FILE --forecasts-sha256 HASH
  --outcomes FILE --outcomes-sha256 HASH --as-of-ns NS --journal PATH
  --expected-head HEAD --out FILE computes one-shot benchmark and appends.
- twin and contagion accept --manifest, --manifest-sha256, --as-of-ns, --out
  for read-only studies.
- verify --journal PATH --expected-head HEAD verifies entire history.
- export --journal PATH --expected-head HEAD --sequence N --out FILE recovers
  private canonical payload.
- neighbors --journal PATH --expected-head HEAD --query FILE --query-sha256 HASH
  --window ID --top-k K --out FILE searches prior analogs.

See dataclasses and tests for manifest schemas. For atlas / benchmark persist
returned head even on PUBLICATION_FAILED; use verified export, do not retry
evaluation. Protect backups and independently retain head. No hosted service
or data redistribution is supplied.

## Remaining empirical qualification

Entitled independently audited equity/options/MBO samples and actual local
receipt clocks; validate raw protocol normalization/corrections against
official book snapshots. Controlled paper execution with broker reconciliation
and preregistered forward outcomes; calibrate model/connection assumptions
with held-out data. Deploy private continuously running capture worker with
secret store and independent watchdog. No synthetic CI result demonstrates
profitability, real fill probability, nanosecond latency, exact institutional
intent, causal impact or authorization for trading. No new hardware,
subscriptions, capital or authenticated external executions were used.
