# APEX VII — futures evidence and path-dependent risk

Research only. No trading authority, real strategy qualification, vendor data
download, or purchase. Wave VI CI #713 passed at 67fd34ab6e2cd59afa205ce6cf7e86f40111ffdd.

## Vendor bridge (metadata only)
`apex_vendor` calls only Databento metadata cost, record count, and billable
size methods through a narrow interface. Requests are regenerated from the
Wave V dated-contract acquisition planner. Explicit network opt-in is mandatory.
Costs round UP to micro-USD, and the batch stops when a declared cap is exceeded.
No retry, historical data request, purchase, or guarantee of charges.
A metadata quote can expire; the final review preserves partial/missing quotes.

Install a reviewed/pinned Databento Python SDK in a dedicated environment.
Provide DATABENTO_API_KEY from private secret storage. Never put credentials
in the manifest, PR, output, command line, or CI logs. Rotate any key previously
shared outside private secret storage. The SDK is not installed in this
offline test environment; real entitlement and endpoint access are unverified.
The metadata methods are documented at:
https://databento.com/docs/api-historical/metadata?lang=python

For already obtained DBN files, an operator can perform local SDK conversion
using DBNStore.from_file(...).to_csv(..., pretty_px=False, pretty_ts=False,
map_symbols=False, mode="x"). Preserve original DBN hash separately, audit
record count against the approved acquisition, and retain the definition file.
The CSV importer requires exactly the documented MBP-1 fixed-price and raw
timestamp columns, allows only known ancillary columns, rejects type/coercion
and identity/window mismatches, and preserves flags and nanoseconds. It does
not decode raw DBN or prove CSV authenticity. The resulting Segment and
NativeRecord roster is an unsigned proposal for the Wave VI capture reviewer.
Reference: https://databento.com/docs/schemas/mbp-1

## Runner and path-dependent evaluation
One matched quantity per campaign; mini maximum 1, micro maximum 10. Each
configuration uses the same signal, dated contract, delay and stress grid.
At entry, the opposite executable side is marked with exit fees reserved.
A stop or partial trigger must wait for a strictly subsequent event and receipt;
the model refuses late, missing, insufficient-size or conflicting fills. The
remaining runner trail ratchets only after a modeled partial; no same-quote
target fills. Fixed-horizon exits remain anchored to the signal, not the entry.
These are quote-crossing scenarios, not actual liquidity or queue models.
No bound on losses between observations; all modeled paths remain conditional
on admitted capture coverage. Unknown paths are retained.

The account evaluator accepts fixed-arm full session rosters in chronological
order and refuses overlap. Choose static, intraday marked or session-close
trailing drawdown, daily loss, floor cap, target, minimum completed sessions,
and maximum best-day share of cumulative net. Evaluate drawdown on liquidation
marks including fees, not the closed P&L alone. Target at session close only.
Breach is terminal and reported without inventing final liquidation. These are
generic illustrative parameters, not verified prop firm rules or payout odds.
Real accounts may use other risk marks, settlement, lockouts, daily limits,
consistency or payout logic; verify terms and actual broker records.

## Local linear economic equivalence
Exact pre-decision paired ETF/futures returns estimate the ETF-on-futures
slope and descriptive fit, then compare signed option dollar delta to integer
micro-contract exposure. Strict prior availability, dated contract and paired
receipt skew required. Reject degenerate, stale, weak, and integer mismatch
cases. Zero exposure is preferable to forcing a mismatched contract.
This is a local exposure approximation, not an option replication, a pricing
model or an out-of-sample estimate. Gamma, vega, theta, basis and future beta
drift are not hedged. Inputs need independent evidence of actual observations.

## CLI
Run `python -m scorpion.apex_wave7_cli MODE --input evidence.json
--input-sha256 SHA --out new-private-output.json`, with top-level
authority RESEARCH_ONLY. Modes:
* csv: path (within input directory), export_sha256, segment_id, symbol,
  publisher_id, instrument_id, start_ns, end_ns, declared_count, definition_sha256.
* metadata: plan, bindings, policy, max_requests; explicitly add
  --allow-metadata-network. Does not call order or historical data endpoints.
* equivalence: exposure, contract, observations, policy.
* runners: plan, segments, records, claim, native_policy, policies, size.
* account: runners input plus sessions, account_policy, arm, delay, stress.
Runners/account require --trust PATH --trust-sha256 SHA, and reconstruct
signed native admission from evidence (do not accept self-hashed runner reports).
All outputs reserve a fresh private file. Failed commands can leave an empty
report. The metadata adapter and normalization are not actual live integration
verification; test fake endpoints and synthetic BBO paths are labeled as such.

Local: PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q

## Subscriber-capacity stress
The capacity command reconstructs signed capture admission and compares
predeclared follower cohorts (delay, accounts, contracts per account) against
a configurable fraction of first subsequent visible BBO size. Same-side
arrivals across signals/cohorts sharing one observed quote compete for one
capacity budget, with deterministic whole-account allocations. Unknown
coverage/late arrivals remain unknown. This is not queue rank, actual fill,
market impact, or a hard capacity guarantee; successive observed quotes may
contain the same resting liquidity, and hypothetical flow changes the book.
Treat these as sensitivity diagnostics, not subscriber limits.
CLI capacity: plan, segments, records, claim, native_policy, cohorts,
capacity_policy; separately pinned trust required.
