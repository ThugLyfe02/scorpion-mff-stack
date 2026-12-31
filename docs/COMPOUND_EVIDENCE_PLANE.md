# Compounding evidence plane

This separate research-plane tranche intentionally does not change order routing,
Ryan's locked MFF rules, live authority, or production promotion. It has no
broker client. Its objective is to accumulate defensible observations even when
there is no trade. Local SQLite is a durable single-node foundation, not a
distributed tick-data warehouse.

## Operational contracts

- `compound.ledger`: FULL synchronous SQLite/WAL, atomic batches, immutable
  observations, original and available timestamps, independent ingestion timestamp,
  provenance labels, conflict detection, verification, backup/restore and anchors.
- `compound.campaign`: shadow/abstain/reject forecasts bound to a snapshot and
  dataset/code/policy/assumptions identity. A fixed initial quote and first
  eligible received endpoint quote determine a direction benchmark, not P&L.
  Unresolved predictions remain in the denominator.
- `compound.alpha`: ten-gene strategy genomes, hypothesis-constrained mutations,
  conservative economic family deduplication, evidence-backed falsification,
  return/drawdown/factor/signal/failure/regime/liquidity/crowding dependency edges
  and descriptive half-life estimates. Unknown correlations are not diversification.
- `compound.execution` / `compound.learning`: 35 delay/limit combinations,
  adverse-exit, displayed-depth and partial-fill modeling, no passive queue
  fill fabrication, grouped right-censored fill incidence, markout coverage,
  matched latency value and paired twin comparisons. Actual fill calibration
  requires actual attempt and markout data.
- `compound.risk`: shared-loading stress distributions with declared weights,
  historical block bootstrap, research-budget clustering and square-root capacity
  sensitivity. These are model-conditional diagnostics, never capital allocations.
- `compound.science`: preregistered role forecasts and Brier calibration,
  separate reviewer and replication identities, effect-stability gates,
  research compute budget and constitutional action allowlist. This verifies
  supplied review records, not independently authenticated scientist identities;
  it does not provision agents, fund API calls or approve model promotions.
- `compound.operations`: bounded, read-only runtime SQLite capture (no private
  Discord raw content), historical Stock Finder bridge, resource pressure
  diagnostics, isolated DB failure drills and sealed local evidence reports.
- `compound.information`: first-observed lead/lag only on explicit matched events
  stratified by regime. Unmatched observations never imply causality.

## Runbook

Install the existing project in a fresh Python 3.13 environment, with dev deps.
Use a separate research database on persistent storage. Verify and back up
before unattended use. Example:

```sh
pip install -e '.[dev]'
ruff check src tests
mypy src/scorpion
pytest
scorpion-compound --lake ./research.sqlite verify
scorpion-compound --lake ./research.sqlite chaos
scorpion-compound --lake ./research.sqlite capture --runtime ./scorpion.db --namespace desk-a
scorpion-compound --lake ./research.sqlite report
scorpion-compound --lake ./research.sqlite import-stock --exchange ./stock-observations.jsonl
scorpion-compound --lake ./research.sqlite backup --target ./research-backup.sqlite
```

`cycle --runtime ... --namespace ... --seconds 60 --iterations 60` is a bounded
sidecar cycle that reads runtime evidence and emits a verified report on each
iteration. A supervisor can restart it, with separate persistent paths and an
operator-configured schedule. It fails loudly rather than disabling the runtime.
Do not deploy a research database inside the production runtime directory.
The optional `--code-hash --policy-hash --fee-bps` triple enables execution
materialization when a trusted provider adapter supplies timely observed signals
and quote events via `observe_market`; none of these options submit an order.

Use `seal --session DATE --code-hash ... --policy-hash ... --assumptions-hash ...
--output PATH` after the session has closed. The report is sealed once per
session; retain its resulting ledger sequence and digest independently (e.g.,
write-once storage managed by a separate principal). A local hash chain and
local clock do **not** establish third-party timestamping. No investor claims
should cite unauthenticated or synthetic evidence as actual performance.

## Evidence status and explicit limits

Current runtime capture is historical and re-scans allowed tables, with
idempotent insert; high-rate provider ingress should use a partitioned writer
before claiming institutional throughput. No actual provider credentials,
market feed, paper broker account, long-running deployment, third-party
timestamp, independent peer identities or licensing agreements are created.
The new service exposes research-only JSON and Python interfaces, not a public
institutional API. The capacity model needs spread/impact/volume calibration.
Real evidence has priority over synthetic results; synthetic drills are kept
separate. A zero-trade session can add meaningful negative and execution-model
evidence without expanding capital authority.

### Dataset marketplace and regression evidence

`register-dataset` binds an explicit JSON array of event IDs to a version,
cutoff, purpose and code/policy/assumption hashes. Reconstruction checks actual
membership, and identical version IDs cannot switch members after the fact.
Observed-only registration rejects historical, synthetic, and backfilled
records. `catalog.publish_research_result` binds outcome evidence to that
registered dataset; it never marks a candidate production-eligible.

`immune-regressions --campaign-id DATE` runs isolated invariant checks and
records a synthetic regression campaign. New incidents are preserved via
`immune.learn_incident`; an unknown failure remains NEEDS_REGRESSION rather
than claiming it has been fixed. The staged result is not a production recovery
certificate. `product-manifest --product research --output PATH` produces
metadata-only evidence references. Other boundaries: execution, forensics,
risk and evidence. Local CLI access is not a commercial license or public
API authentication; a future service must enforce independently supplied grants.
