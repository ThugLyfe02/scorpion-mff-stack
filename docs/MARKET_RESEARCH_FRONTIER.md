# Market research frontier

Research-only extension of market intelligence assets. No strategy promotion,
broker calls, capital authority, real fills or data redistribution. It uses
pinned, operator-provided source files; synthetics are not market evidence.

## Seven assets
- Failure atlas: strategy/market/regime grouped missing, nonpositive, unsupported
  severe stress and stress nonpositive counts. Preserve original holdout roster.
- Adversarial validation: frozen four scenarios (baseline, 10-bps friction and
  50% displayed-depth haircut, 1-second latency with friction, 5-second latency
  with 25-bps friction and 75% haircut). Marks are hypothetical quote comparisons,
  not matching-engine simulation. Missing observations suppress complete-cohort
  means. Require five declared groups and five observations.
- Contamination admission: one role per frozen study, declared source event and
  record identity uniqueness, point-in-time quote receipts, elapsed labels,
  historical cutoff, embargo, exact plan/tape digest. Separate private SQLite
  registry rejects reuse of studies, event hashes, record hashes and overlapping
  declared leakage-group intervals across campaigns, including FIT. Atomic
  compare-and-append against an external independently retained head.
- Intelligence half-life: first measured half crossing on the fixed
  0/250/1000/5000ms delay grid, by caller/market/regime. No extrapolation or
  exponential fit. Nonpositive or incomplete baselines are explicitly reported.
- Opportunity-cost ledger: declared missed/rejected immediate quote mark versus
  no exposure; delayed immediate mark minus delayed quote mark. Negative
  opportunity is retained, not relabeled as lost profit. Observed fills and
  unknown dispositions do not get invented counterfactuals.
- Research prioritization: unresolved severe-stress coverage per declared cost
  unit, deterministic tie-break; not forecast ROI, a trading signal or spending
  permission.
- Tenant gateway: distinct per-tenant report and request key, separate licensing
  issuer, signed audience/product/report/license-bound request with five-minute
  maximum lifetime, atomic nonce and lifetime quota, explicit policy activation
  and irreversible in-place scope narrowing. Only existing fixed coverage
  products can leave this boundary, not the frontier's private study-level rows.

## Operation
Use the existing market-study plan and market-quote tape format. Build a
`scorpion.research-frontier-plan.v1` JSON gate (without surrounding spaces)
with authority RESEARCH_ONLY, plan_sha256, tape_sha256 (exact input file hashes),
registered_ms (declared freeze), fit_cutoff_ms, embargo_ms, rows. Every row has
study (identity), role (FIT/HOLDOUT; must match plan split), source_event_sha256,
source_record_sha256, leakage_group (opaque token), feature_start_ms,
label_available_ms, disposition (REJECTED/MISSED/DELAYED/OBSERVED/UNKNOWN),
declared_delay_ms (positive only for DELAYED), research_cost_units (positive).
The gate is a retrospective audit manifest including outcomes, not evidence
that the holdout was genuinely registered prospectively. Source identities,
roles, clocks and classifications remain declarations, not independent truth.

Run with private inputs and output directory:
```sh
python -m scorpion.market_research_frontier --plan PLAN --plan-sha256 PLAN_HASH \
 --tape TAPE --tape-sha256 TAPE_HASH --gate GATE --gate-sha256 GATE_HASH \
 --as-of-ms EPOCH_MS --out REPORT
python -m scorpion.market_frontier_registry init --journal PRIVATE/holdout.sqlite
python -m scorpion.market_frontier_registry append --journal PRIVATE/holdout.sqlite \
 --expected-head PREVIOUS_HEAD --plan PLAN --plan-sha256 PLAN_HASH \
 --tape TAPE --tape-sha256 TAPE_HASH --gate GATE --gate-sha256 GATE_HASH \
 --as-of-ms EPOCH_MS
python -m scorpion.market_frontier_registry verify --journal PRIVATE/holdout.sqlite \
 --expected-head INDEPENDENTLY_STORED_HEAD
```
First head is 64 zeroes. Persist returned head independently of the DB. Verify
before relying on results. Journal is bounded; do not silently rotate or reset.

Tenant policy schema scorpion.tenant-policy.v1, authority AGGREGATE_REVIEW_ONLY,
licensing_key (hex Ed25519 public key), tenants list of tenant (opaque audience),
request_key (hex Ed25519 public key), report_sha256 (existing market asset report),
products (sorted fixed product names), quota (lifetime limit), revoked (boolean).
Use canonical stable_hash(policy) as operator pin. Tenant request payload schema
scorpion.tenant-request.v1, authority AGGREGATE_REVIEW_ONLY, tenant, nonce,
report_sha256, product, license_sha256 (canonical envelope hash), issued_at,
expires_at (UTC ISO seconds). Sign signing_bytes(payload) externally. Submit
payload/signature JSON envelope. Existing market asset license also required.
Use module market_tenant_gateway init / activate / redeem --help. Operator
selects trusted private paths; never pass arbitrary tenant-provided paths.
No HTTP endpoint, public auth session, hosted worker, billing or market-data
redistribution entitlement is supplied. License issuer/key rotation and quota
state recovery require an independent privileged operational process.
Quota/replay state is local; keep it backed up and do not roll back or reset it.

## Trust ceiling
No independent source attestations, verified group independence, causal
identification, statistically proven alpha, market impact or realistic fill
capacity. Declared IDs can be fabricated; a different registry or unpinned
rollback is not detected. Aggregate suppression is not differential privacy.
Deployment needs external head custody, secured runtime and authenticated
transport, entitlement checks, paper broker supervision, and independently
approved evidence qualification. No real orders or market-data purchases.
