# Liquidity-conditioned execution genome and conserved knowledge receipts

## Purpose and boundaries

This extension observes, discovers and rejects **modeled** research policies.
It imports no brokerage APIs, never sends orders, never changes runtime
configuration, never allocates capital and never self-promotes. Its estimated
quantity is a clipped paired difference in the existing quote-supported grid.
Displayed depth is not actual fill probability, market impact, P&L or causal
latency. The existing registered-campaign verifier, execution grid, prediction
recipe and capital gates have not been changed.

## Research protocol

1. Independently rerun the already registered sealed campaign's grid verifier.
   Reconstruct every eligible opportunity, including absent outputs. The context
   is the last observed quote strictly before the signal's ledger sequence.
   Unknown depth, invalid or stale quotes and missing contexts cannot acquire
   future information; they fall back to the fixed CROSS/250ms benchmark.
2. Partition liquidity by 10bps spread and whether both displayed sides cover
   the hypothetical quantity (four possible genes). The complete bounded action
   universe is the existing 35 style/delay cells. Passive queue uncertainty
   remains unknown. No individual opportunity selects the best realized cell.
3. Split the latest compatible, already settled discovery campaign into earlier
   fitting sessions and later validation sessions. Test all non-benchmark cells
   globally and per supported regime, retaining failures. Freeze a conditional
   map only if untouched validation beats BOTH the fixed benchmark and the
   earlier-fit-only fixed challenger, including paired coverage, active action
   coverage, leave-one-session-out lower bounds and support in every active gene.
4. Commit one immutable plan before the next registered holdout starts.
   Settlement must have been available at the commitment, with disjoint New York
   sessions and exact registered scope. Transactional selection rechecks that
   no newer compatible training campaign was admitted during discovery.
5. Independently replay the entire plan and unchanged policy after holdout
   settlement. Negative cases and all missing cells remain in the denominator.
   Equal-weight session intervals are deterministic missingness bounds, not
   confidence intervals or estimates of risk-adjusted returns. A gene absent
   from the holdout cannot qualify. No successful gate grants trading authority.
6. Retain a scope/recipe/regime/action/gate fingerprint for losing gene
   hypotheses and a separate exact-genome failure signature for the holdout.
   The central evidence-room inventory reports recurring failures without
   exposing instrument or message identities. It does not pool performance.

The settlement timer runs the bounded `execution-genome` command with at most
10 freezes and 10 scores per pass. It never creates retroactive plans.
Version-pinned unfinished trials remain visible and require an archived exact
recipe for reproduction; the scheduler does not silently rewrite them.
The MFF deployment config still pins the installed producer fingerprint:
updating it requires the existing operator-controlled preflight and compatible
future registered campaigns. Prior scopes are retained, not merged.

## Stock Finder evidence conservation

The receiver now verifies that cumulative full-sample Brier and prior-Brier
loss mass can grow only by bounded new scored outcomes; the calibrated subset
and its complement must independently conserve mass. Issued accuracy must
identify an integer correct count whose change cannot exceed new issued labels.
An unchanged number of snapshots cannot acquire new candidates or forecasts,
and newly scored outcomes cannot exceed new label events. Authenticated but
arithmetically impossible revisions fail before durable append and ACK.

The evidence room derives the last ten checkpoint arrivals per stream, including
new snapshots, forecasts, scored labels, calibrated/issued subsets and
incremental proper-score summaries. The first is an initial catch-up, not
evidence accumulated during an observed market interval. These increments
describe resolution arrival, not market-session returns, causal improvement,
or independent market verification. The aggregate transport wire protocol is
unchanged; the supplier still owns the raw observation truth. No statistical
significance or live execution claim is made.

## Verification and operations

```sh
scorpion-compound-ops execution-genome --lake /var/lib/scorpion-research/evidence.sqlite
scorpion-compound-ops evidence-room --lake /var/lib/scorpion-research/evidence.sqlite --destination /var/lib/scorpion-research/evidence-room
```

Use the existing paper/research service sandbox and NO_TRADE operational
boundary. Neither command enables or configures a brokerage adapter.
