# Institutional research portfolio and contextual replication

Private, offline, research only; no broker access, provisioning, payment, training,
promotion or live execution authority. Use the existing institutional asset
journal and memory CLI. This extends rather than replaces the benchmark,
learning-rule, resource-velocity, and execution-calibration modules.

## Compounding assets

1. **Cost and failure memory.** One frozen portfolio policy per journal fixes
   evidence class, declared maximum research budget, expiration time and meter
   public key. A reservation atomically registers the learning plan and holds
   its declared worst-case cost under the journal's existing CAS transaction.
   A resolved result does not release the hold; only a signature binding a
   unique receipt, policy, plan, recomputed result, declared CPU/time and cost
   settles it. Failed and incomplete experiments count toward costs. Actual
   declared overruns are retained rather than rejected. Outstanding holds
   survive expiration and restart. No automatic budget refill or cancellation.
2. **Contextual replication graph.** A reservation may reference a distinct
   source claim only if *all* source campaigns are resolved above their fixed
   thresholds, precede the target freeze and satisfy the source embargo.
   Target and source must share candidate and baseline revision, target definition,
   feature recipe set, evidence class and learning rules. Source/target
   declared leakage groups must be disjoint; repeated target experiments on
   an edge must also use fresh groups. The existing archive reserves case IDs,
   source IDs and instrument/group time windows. Three settled target cohorts
   and no adverse, pending or unlinked target attempts are required even for
   a review-only replication status. Subsequent adverse source or target
   results can withdraw the positive diagnostic. This measures contextual
   replication of a fixed model comparison, not cross-model training or
   learned causal transfer.
3. **Private research economics.** Exact rational paired-Brier gain and mean
   gain per declared dollar are exposed only with at least three budgeted,
   settled, comparable cohorts and no omitted unbudgeted cohorts for that
   claim. Negative gains are retained; missing labels, inadequate coverage
   and outstanding costs suppress the aggregate. No ranking across
   heterogeneous targets/contexts or evidence classes. Zero declared cost
   suppresses the per-dollar ratio.

## Operator workflow

Use the pinned private manifest, journal path, expected external head, declared
clock and private output of `python -m scorpion.institutional_memory_cli`.
The schemas and exact field contracts are in
`institutional_research_portfolio.py`; executable examples in
`tests/test_institutional_research_portfolio.py`.

1. Submit `scorpion.research-portfolio-policy.v1` at its frozen clock.
2. Submit `scorpion.research-portfolio-reservation.v1`, embedding the full
   learning plan. Its source claim is null for a new study. Never reuse the
   same plan via standalone learning admission.
3. Finalize via the existing learning-finalize manifest with the complete
   declared evidence, including missing outcomes when appropriate.
4. Submit `scorpion.research-portfolio-settlement.v1` at the receipt's metered
   clock. Sign using the independent meter's private key outside Scorpion;
   only the pinned public key belongs in policy. Receipt amounts are integer
   micro-USD and CPU time is nanoseconds.
5. Query `scorpion.research-portfolio-report-input.v1`. Save each resulting
   journal head to the independent checkpoint store; do not infer it from
   the local database when integrity is in doubt.

The portfolio does not prevent researchers from using existing unbudgeted
learning workflows; such cohorts are explicitly counted and suppress selected
claim economics. A policy is immutable and bounded to one journal lifecycle.
Do not treat expiration, a positive replication diagnostic, or a receipt
signature as permission to spend.

## Validation and limitations

All examples use deterministic synthetic data and ephemeral signing keys.
Signatures prove control of a pinned key, not invoice accuracy, independent
meter ownership or an external timestamp. Declared source/group non-reuse
does not prove economic independence; correlated instruments, aliased source
identities and repeated claims in another journal remain possible.
Three cohorts are a minimum disclosure criterion, not statistical significance.
No portfolio-level performance, executable alpha, latency, profitability,
actual compute usage or vendor entitlement is certified. Connect external
resource enforcement and independently witnessed time and data lineage before
allocating real compute; connect licensed, approved capture and the supervised
paper campaign before drawing conclusions about trading utility.

## Execution-context diagnostics

Query `scorpion.execution-regime-profile-input.v1` via the same CLI with
`model_revision_sha256`, `account_pin` and `data_class`. The report uses
fixed instrument, side, order mode and *configured* delay buckets
(sub-millisecond, 1–100 ms, 100 ms or greater). It includes all matching
predeclared cases, suppresses aggregate residuals for unresolved or
incomparable cases and for non-flat declared accounts, and needs at least
three cohorts and five cases per stratum. Equal cohort means prevent a
large single session from dominating. These are execution contexts, not
measured latency or volatility/liquidity regimes. No calibration parameters
are modified automatically; actual measured market regime tags and
independently reviewed captures remain prerequisites for market-regime
calibration.
