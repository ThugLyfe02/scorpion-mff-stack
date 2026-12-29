# Institutional evidence integrity frontier

All interfaces in this change are offline, private, research-only. No live
order or model promotion path is added. Manifests are canonical private JSON,
SHA-256 pinned, and the memory CLI requires the independently retained journal
head. Registration clock and timestamps are operator declarations, not external
trusted time. No source or market-data license is acquired by these tools.

## P0: independent broker evidence
Use the institutional memory CLI with a
`scorpion.broker-evidence-challenge.v1` manifest:
`{schema, authority, challenge}`, where challenge contains account_pin,
data_class, solvency_policy_sha256, nonce_sha256, reviewer_key, frozen_ns,
expires_ns and the current journal_head. The registration is CAS-linked.
Never put account credentials or raw API secrets in a manifest.

Collect separately signed broker observer and internal reconciler statements
using the existing solvency snapshot format. The third reviewer signs
`institutional_broker_authority.signing_bytes` over a receipt binding the
challenge digest, both exact signed snapshot digests, reviewed_ns, endpoint_class
(PAPER or SYNTHETIC), and decision REVIEWED_DECLARATION. Finalize with
`scorpion.broker-evidence-finalize-input.v1` and the nested
`scorpion.independent-broker-evidence-input.v1` manifest. Registration, unique
nonce, unique source digests, deadline, signature and reconciliation are
rechecked on replay. Acknowledging a declaration is not proof that a broker
API supplied that data. Views retain failed solvency diagnostics. Raw signed
snapshots are private journal material; no remote broker authentication happens
in this interface. Standalone preview never claims single-use admission.

## P0: contamination quarantine and alpha dependency cartography
Register `scorpion.contamination-policy.v1` with independently managed
reviewer_key and frozen_ns. Append `scorpion.contamination-incident.v1`
with a signed receipt containing policy_sha256, root_sha256, case_sha256,
reason and reviewed_ns. Reasons are restricted to the enumerated source,
lookahead, licensing, meter and replay integrity categories. The root must be
known and the policy cannot be replaced. An incident is immutable; there is no
silent unquarantine. Distinct downstream evidence is not removed, but exact
dependencies of a quarantined root are blocked from new passport registration,
finalization and ordinary export. A recipient of a previously exported capsule
must still receive a separately signed receiver-side revocation (existing inbox
API). This is not a universal execution or model deployment gate.

Query `scorpion.dependency-cartography-input.v1` to obtain exact declared
digest edges, affected descendants and impact counts. Graph edges do not imply
causality, counterparty identity, or exhaustive lineage. Missing dependencies
must be addressed before wider promotion. The report is private; no artifact
with external source restrictions should be redistributed.

## P0: continuous institutional replay observatory
Use compounding CLI `scorpion.replay-observatory-input.v1` with captures,
plan and plan_pin. It validates the entire predeclared schedule including future
windows, evaluates elapsed and available sources through the existing reviewed
capture continuity engine, explicitly marks missing sources and retains pending
windows. Deadline-based availability prevents late signed reviews from becoming
on-time observations. A pinned schedule alone is not evidence that 24/7 workers
are deployed; calendar, feed entitlement and external head witnesses remain
operator duties. Separate reports cannot be silently substituted for one another.

## P1: derivatives risk and adversarial portfolio scenarios
Use compounding CLI `scorpion.adversarial-portfolio-scenarios-input.v1`
with plan and plan_pin. The plan contains frozen_ns, positions, underlyings
(integer microdollar spots), and paths. Each position specifies instrument,
underlying, asset_class, signed integer quantity, multiplier, mark_microusd,
maintenance_per_unit_microusd, and option (null except for OPTION).
Option fields: right, strike_microusd, iv_ppm, rate_ppm, expiry_ns. Each step
has strictly increasing elapsed_ns, complete spot_shocks_ppm and additive
vol_shocks_ppm maps, margin_multiple_ppm (at least one), liquidity_ppm,
liquidation_cost_ppm, residual_cost_ppm, cumulative_financing_microusd.
Paths are absolute shocks to baseline, not incremental. Friction is a declared
per-contract bound based on the greater of current and base mark times multiplier.
For equities and futures, price sensitivity is proportional; European options
use Black-Scholes mark-anchored change and intrinsic value at expiry. No dividends,
early exercise, volatility surface arbitrage, exercise assignment, portfolio margin
netting, contract roll or clearing-house SPAN are modeled. Floating pricing
approximations are rounded to integer microdollars; downstream solvency accounting
is exact. Never claim guaranteed margin sufficiency. Reconcile scenario roster
with broker/ledger snapshots and freeze scenario_sha256 in the existing solvency
policy before assessment. Different hedge legs can move in opposite directions.

## P1: economic fragility and research opportunity cost
Memory CLI `scorpion.economic-fragility-input.v1`: account_pin,
model_revision_sha256, data_class, spread_cutpoints_ppm, minimum_cases_per_cell.
Compare adjacent matched capital campaigns and their cost/fill changes. Abstain
on overlapping schedules, missing cost/replay cells, shared capture heads,
quarantine, unqualified campaigns, incompatible cost assumptions or sparse cells.
This is descriptive and deliberately not a causal loss attribution.

Memory CLI `scorpion.research-opportunity-cost-input.v1`: compares settled
all-cohort Brier improvement rates across identical declared baseline, target,
data class, recipes, rules and context. Includes unresolved and unbudgeted attempts;
incomplete scopes abstain. Cost is a signed declared meter, not verified invoices,
and a gap to the best observed rate is not expected return or a spending decision.

## Deployment order
1. Rotate previously exposed keys, place replacement credentials in a dedicated
   host secret manager, configure independently held review and witness keys.
2. Establish a precommitted capture roster, retain immutable licensed data and
   independently witnessed checkpoints. Exercise stale-head and missing-source
   recovery before scheduling the production worker.
3. Carry out a separately authorized supervised paper campaign; independently
   observe terminal orders, executions, broker statements and reconciled cash.
4. Calibrate scenario pricing/margin against licensed option chains, broker rules
   and actual paper statements. Then validate on withheld regimes and faults.
5. Tie the quarantine ledger into every downstream consumer and separately
   administer revocation delivery; collect explicit receipt of downstream removal.
6. Require independent operator qualification before any capital authority changes.
