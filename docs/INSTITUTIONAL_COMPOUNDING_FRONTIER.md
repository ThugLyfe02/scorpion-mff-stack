# Institutional compounding frontier

These release components are offline, local, and research-only. No calls to
brokers, data vendors or external recipients, no model promotion, and no
capital authorization. They extend the existing verified memory CLI.

## P0: persistent cross-system learning inbox

`institutional_learning_inbox` is a standalone receiver for independently
signed transfer passports. Its immutable trust policy is pinned separately,
specifies receiver identity, validity interval, dedicated revocation key and
a bounded allowlist of plan/policy digests, reviewer public keys and data
classes. It never accepts trust material from a capsule. A pre-authorized
reviewer's signature, expected plan, exact policy, data class, expiry and
no-authority fields must all match. Accepted **and rejected** capsules occupy
the one-use plan slot. Unknown, expired or revoked plans fail closed.

The private SQLite store uses an externally pinned hash-linked head,
transactional compare-and-swap append, canonical payloads and complete replay.
Revocations are independently signed and may preempt a never-received
capsule. Revocation is permanent within the pinned policy. Reports retain
expired/revoked/rejected records rather than erase them. Policy rotation,
trusted wall clock and independent head custody must be supplied by the
operator; report times are declared. This does not verify the broker,
economic claims, upstream licensing or true key custody.

Operator CLI: `python -m scorpion.institutional_learning_inbox` with action
initialize, append or report, private policy file, policy pin, journal path,
expected head, and as-of ns. Append also needs a private manifest and
SHA-256 pin; report needs a new private output path. Initialization requires
genesis and a nonexistent journal in a private directory. No raw capsules
in stdout. Retain each new head externally before subsequent access.
No RSI/HIVE daemon is deployed; each can host this same receiver with its own
explicitly pinned trust configuration.

## P0: reconciled solvency scenario lab

`scorpion.solvency-twin-input.v1` in the existing institutional memory CLI
requires a separately pinned policy digest, distinct broker-observer and
ledger-reconciler public keys, two role-domain-signed snapshots, expected
account and data class, freshness and skew bounds, and a full scenario
roster committed by policy. Matching cash, marked equity, complete sorted
position roster, working-order count, and distinct declared source hashes
are required. Unmodeled working orders, mismatch, stale snapshot or
inconsistent initial equity refuse solvency assessment; no attractive
scenario metrics survive a reconciliation failure.

Supported signed position declarations are USD linear equities (multiplier
one), options (explicit premium marks and contract multiplier), and futures
(variation settled through the initial mark, subsequent variation P&L).
Scenario paths use absolute marks, explicit maintenance margin per signed
unit, cumulative financing debit, available liquidation units, and direct
liquidation and residual-haircut costs per unit. All calculations are exact
rationals; the minimum per-position unit coverage avoids netting shares
against contracts. Worst mark drawdown and stressed margin headroom are
reported, with mandatory joint adverse price scenario coverage and duplicate
path detection. No option pricer or realized futures settlement feed,
portfolio-margin model, dynamic liquidation, probabilities, real broker
reconciliation, or source authenticity is certified. The signed snapshots
are declared inputs, not permission to trade.

## P1: observed-size support frontier

`scorpion.observed-size-frontier-input.v1` uses a capital policy anchor and
all registered capital campaigns in the same model/account/data class.
A fixed size and relative-spread grid, minimum case and cohort counts, worst
cost threshold, and minimum fill must be provided. Exact instrument, side,
mode and spread bucket are retained. Missing, pending, unqualified, mismatched
stress assumptions, shared capture lineage or unlisted observed sizes prevent
a supported prefix. A larger observed size cannot jump over an unsupported
smaller size. No extrapolation or market-capacity claim is made.

## P1: strategy genealogy and marginal research accounting

`scorpion.research-genealogy-input.v1` derives all transfer edges in an account
and data class from a pinned journal head, keeping unresolved, overdue and
negative findings. Shared capture heads and declared revision cycles are
visible; a graph edge is a declared relationship, not causality or actual
model lineage. Distinct failure fingerprints and current signed acceptances
are counted alongside total declared research units. These are descriptive
diagnostics, not compute meter receipts, market impact, causal gain or ROI.

## Operational boundary

The existing capture continuity, private spool, checkpoint and systemd drain
components remain unchanged. Continuous capture requires a dedicated host,
entitlements, producer/reviewer custody, expected-head operations and an
independently supervised prospective campaign. The new diagnostics do not
replace that operational evidence. Existing counterfactual regret remains
execution-case-based; dynamic multi-asset counterfactual liquidation and
validated cross-system production ingestion are still separate milestones.

## Paired portfolio counterfactuals

`scorpion.solvency-counterfactual-input.v1` accepts the same signed baseline
and at most 16 complete hypothetical static reductions. Alternatives cannot
add positions, increase sizes or flip signs. Explicit unwind costs are
charged against the hypothetical initial cash; futures start from the same
variation-settled mark. All alternatives share the original scenario marks,
financing and per-unit stress assumptions. For each step the report exposes
paired margin-headroom deltas and the worst such delta. It does not select
a winning strategy, rank executable trades, or represent fills. Alternative
cash and positions are hypothetical despite the signed base; if baseline
reconciliation fails, no paired output is emitted.
