# Execution intelligence transfer and economic stress laboratory

Research-only extensions of the verified private institutional asset journal.
No broker calls, capital authority, data acquisition, model deployment or
automatic training occurs. No result proves predictive alpha.

## Prospective execution learning transfer

Register `scorpion.execution-transfer-plan.v1` with:

- `authority`: RESEARCH_ONLY; source and target capital policy SHA-256s.
- Frozen declared time and terminal deadline (strictly later than target
  capital cutoff). Source capital result must already exist; target must be
  registered but have no archived execution observations or decisions elapsed
  at the freeze. External trusted timestamps and independent custody remain
  prerequisites for claiming a genuinely prospective observation.
- Distinct declared model revisions, same account pin and data class, identical
  stress fee/impact/residual assumptions. Source can be reused for navigation
  but target can participate once only, including failure.
- Sorted, unique spread cutpoints in ppm; minimum 2–100 cases per cell;
  maximum allowed mean/worst cost and fill deterioration in ppm, and bounded
  declared research units. No automatic resource reservation or spending.

At or after the frozen deadline, send
`scorpion.execution-transfer-finalize-input.v1` with the plan SHA-256.
The target capital result must exist by that deadline. Both capital reports
must pass their own review thresholds. Cases join archived regret decision
touches with the independently replay-witnessed capital stress cases. Cells
match exact instrument, buy/sell side, aggressive/passive mode, requested share
quantity and a fixed relative quoted-spread bucket. The spread is computed
exactly as 2*(ask-bid)/(ask+bid); bucket boundaries belong to the upper bucket.

The red-team gate refuses missing cases, shared capture policy/head, unmatched
cell support, sparse cells, unqualified parent economics, excessive mean or
worst stressed cost deterioration, or excessive fill degradation. Every cell
is retained; no favorable cell cancels a failed stress gate. Failed or late
reviews are immutable one-shot results, and an unresolved attempt remains
visible. Journal scans recompute every result and reject a mismatch.

Spread is only a liquidity proxy. There is no inferred hidden liquidity,
depth or capacity certification. Matching does not balance all confounders
or verify that a revision ran. No causal transfer, independent statistical
replication, profit claim or actual execution policy selection follows.
The evidence graph links both capital policies with explicitly declared
source/target relationships, not deployment or causal edges.

## Intelligence yield accounting

Read-only `scorpion.execution-intelligence-yield-input.v1`, requiring only
schema and authority, verifies the selected journal head. Counts all attempts
including open, overdue, rejected and passed; reports completed reviews and
passes per 1,000 predeclared research units, pass fraction over all attempts,
and failure flags (negative research findings) separately for synthetic and
declared external paper. Units are not metered costs, ROI, independent evidence
or realized economic benefit. This complements rather than replaces the
existing signed research-resource accounting. No allocation is automatic.

## Portfolio-level economic simulator

Read-only `scorpion.portfolio-economic-simulator-input.v1` accepts hypothetical
signed integer equity quantities, integer initial USD microprices, USD microcash
(may be negative), and 2–32 simultaneous shock scenarios, each with 1–24 steps.
Each step must include exactly one shock per instrument; shock returns are
absolute from initial price, not compounded from the prior step. Every shock
includes maximum declared liquidatable quantity, liquidation cost ppm, and
residual haircut ppm at least that cost. Short and long liquidation friction
both reduce stressed equity. Positions remain static within and across steps;
no executable liquidation or fill model.

Reports exact rational marked and liquidation-adjusted equity, net/gross
notional, gross leverage, peak-to-trough mark drawdown, gross concentration and
notional-weighted liquidation coverage. Each threshold must pass each step;
initial gross and concentration are checked separately. Insolvency is flagged.
The portfolio is bounded, single-currency and linear; no options/futures
multipliers, financing, borrow, margin calls, dynamic rebalancing, market
impact calibration, real position reconciliation or VaR. Scenario assumptions
are not probabilities and the “pass” status is not capital-preservation proof.

All manifests use the same private memory CLI and externally pinned journal
head. Simulator and yield queries do not mutate the journal. The simulator
returns a manifest commitment and journal head for reproducibility, not
evidence that a broker held those positions or that the scenarios occurred.

## Independent cross-system diagnostic passport

Optional `scorpion.transfer-passport-policy.v1` registration binds a transfer
plan, a separate Ed25519 review key, freeze, review deadline and expiration.
Register before target decisions or observations; the reviewer key cannot
match any of the existing capital witness, regret, or execution reviewer
keys on either endpoint. Capture-specific key custody and actual independence
remain external obligations. One review per transfer, including rejection.

After the transfer result, preview `scorpion.transfer-passport-preview-input.v1`
with policy SHA-256 and decision (`ACCEPT_DIAGNOSTIC_ONLY` or
`REJECT_DIAGNOSTIC`); only a threshold-passing transfer can be accepted.
Sign the exact preview receipt using the precommitted key and
`signing_bytes`; finalize `scorpion.transfer-passport-finalize-input.v1`
at the same declared review clock, with signature. Journal replay recomputes
the receipt and verifies the signature; no duplicate admission. Export
`scorpion.transfer-passport-export-input.v1` before expiration, with policy
SHA-256. The compact signed capsule contains digests and dispositions, not
symbols, account IDs, raw reports, prices or capture locations.

The receiver can use `institutional_transfer_passport.verify_capsule` with
separately pinned trusted public key, expected policy and transfer plan
digests, expected data class and current time. This is a cryptographic
verification interface, not a deployed RSI/HIVE importer. Receiver-managed
deduplication, revocation, source-evidence validation and licensing remain
required. A signed negative finding is transferable as a rejection; no
capsule grants order, training or model-promotion authority.
