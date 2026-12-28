# Market intelligence asset pipeline

This integrates seven offline research views plus an eighth, a signed
aggregate analytics access boundary. It is designed to turn authorized,
normalized quote observations into persistent research assets. No component
submits, recommends, sizes or routes live or paper orders. It does not
retrieve or purchase market data. Until the private worker and data entitlements
are available, real observation collection is an operational blocker.

## Common research contract

All report results are **quote-mark research**, not executable fills, account
returns or statistical estimates of strategy alpha. Displayed bid/ask size is
not execution capacity. Market-specific tick size, queue, spread/impact,
commissions, instrument multipliers, exchange calendar, roll and expiry
normalization must be independently supplied and validated upstream. This
pipeline accepts normalized micro-USD per quoted unit integer prices, explicit
contract multipliers, integer quantities, and declared round-trip micro-USD
fee per share/contract. No estimate of customer wealth or capital is used.

Plan and tape are private JSON files (0600, owner-controlled). Supply their
exact SHA256 byte pins separately and retain the pins and original authorized
files outside the report. A pinned hash does not prove source authenticity.
Instrument, caller, strategy, pair and study identifiers are 16-byte lowercase
hex pseudonyms; keep the mapping separately. Do not put raw names, Discord
IDs, licensed records or account details in disclosed products.

Plan keys (strict exact roster):
- schema: scorpion.market-study-plan.v1; authority: RESEARCH_ONLY
- data_class: SYNTHETIC, DECLARED_HISTORICAL or DECLARED_PROSPECTIVE
- registered_ms, split_ms, max_quote_age_ms (UTC Unix milliseconds, except age)
- studies: list (maximum 2,000), each with identity, strategy, caller,
  instrument, market (EQUITY/FUTURE/OPTION), regime (TREND/RANGE/STRESS/UNKNOWN),
  regime_ms, known_ms, exit_ms, direction (+1/-1 analytical mark),
  quantity, multiplier, fee_per_unit_micro, pair (opaque ID or null).
- research_trials: list of matched declared research trials (identity, domain
  market, baseline_cost, candidate_cost, baseline_success, candidate_success).
  Costs are matched declared units, not actual spending. These retrospective
  research labels are not predictive market features.

Tape keys: schema scorpion.market-quote-tape.v1; authority RESEARCH_ONLY;
quotes list (maximum 100,000) of instrument, event_ms, receipt_ms,
bid_micro, ask_micro, bid_size, ask_size. Future receipts after analysis cutoff
are refused. Source event time cannot exceed receipt time; earlier market
event arriving later cannot replace a newer event. Conflicting prices and
sizes at the same latest source timestamp invalidate the quote until a newer
event becomes visible. Quote lookups are indexed by receipt cutoff. No future
quote is used for entry/exit marks.

A prospective declaration requires registration no later than each decision
and regime observation no later than the decision. These are declared clocks
only, not independently trusted timestamps. For historical experiments use
DECLARED_HISTORICAL; frozen cohort selection, chronology and independent
provenance remain necessary before economic evaluation.

## Research assets emitted

1. Memory: fixed pseudonymous study roster including every missing mark.
2. Decay: predeclared split; same strategy/market/regime group compared across
   early/late fixed cohorts. Not a structural-break significance test.
3. Counterfactuals: 0/1/5-second delayed entry, same exit, same direction and
   quantity, paired comparisons. Inapplicable delays remain unknown.
4. Caller fingerprints: within caller pseudonym/market/regime, fixed cohort
   positive-count and one-second delayed mark difference. No caller rankings.
5. Capacity: 1x/2x/4x displayed-depth support and quote marks using a 50%
   depth haircut. It is a screening sensitivity, not a safe position size
   or market-impact model.
6. Transfer: exactly two different markets per predeclared pair, same
   strategy, regime, direction, decision/exit endpoints. Basis-point mark
   comparison only, not evidence of causal transfer or hedge equivalence.
7. Research economics: reuse BASILISK matched-trial yield calculations;
   report cost delta and regressions from declared inputs. No budget execution.
8. Licensing: signed scoped coverage-only projections (see below).

Means, positive counts and deltas are suppressed when either cohort has fewer
than five observations or any missing mark. Missing/unknown studies never
disappear. Pairs are declared, not proof of independence. Basis points are
floored conservatively and normalized to entry mark, not to account capital.
No outcome improvement, strategy promotion, causal significance or future
returns are certified.

Run with private exact file pins:

    python -m scorpion.market_intelligence_assets --plan plan.json --plan-sha256 PLAN_SHA --tape tape.json --tape-sha256 TAPE_SHA --as-of-ms CUTOFF --out report.json

## Durable internal memory

Create a dedicated private state directory (0700) and invoke:

    python -m scorpion.market_asset_memory init --journal memory.db
    python -m scorpion.market_asset_memory append --journal memory.db --expected-head PRIOR_HEAD --plan plan.json --plan-sha256 PLAN_SHA --tape tape.json --tape-sha256 TAPE_SHA --as-of-ms CUTOFF
    python -m scorpion.market_asset_memory verify --journal memory.db --expected-head NEW_HEAD

Genesis is 64 zero hex digits. CLI append recomputes the report from both
byte-pinned sources, then atomically inserts its report and study index using a
SQLite rollback journal, synchronous FULL, and BEGIN IMMEDIATE. Archive all
elapsed studies, even those with missing quote evidence. Pending exits cannot
be archived yet. Study and declared research trial IDs are unique across the journal; relabeling the same
underlying signal cannot be detected without upstream source identity custody.
Archive cutoffs cannot regress. Verify hash chain and exact secondary index
against independently retained head; this journal is not independently
witnessed, and a compromised actor able to rewrite both head and database can
defeat local integrity. Bounded 1,024 reports / 128 MiB; archive separately
before full. No automatic deletion, rotation or live data acquisition.

## Institutional aggregate access

Existing institutional vault accepts MARKET_STUDY_SYNTHETIC,
MARKET_STUDY_DECLARED_HISTORICAL, MARKET_STUDY_DECLARED_PROSPECTIVE. These
project only known vs total baseline quote marks, not profits or successful
trades. Classification is preserved. Vault source audit and signed disclosure
rules still apply.

The separate market_asset_license module exposes a transport-independent
coverage-only product boundary, not a publicly hosted API, login, tenancy,
metering, customer billing, proof of licensing rights or revocation system.
An external reviewer signs exactly the payload via Ed25519
market_asset_license.signing_bytes(payload). Keep signing key off workers and
use a distinct analytics-signing key (never an order permit key).
Payload keys:
- schema scorpion.market-analytics-license.v1; authority AGGREGATE_REVIEW_ONLY
- audience (opaque 16-byte hex), report_sha256 (exact internal report digest)
- products, sorted unique list of COUNTERFACTUAL_COVERAGE, CAPACITY_COVERAGE,
  TRANSFER_COVERAGE, RESEARCH_TRIAL_COVERAGE
- issued_at / expires_at canonical UTC seconds; maximum seven days validity.

Envelope has exactly payload and signature (64-byte lowercase hex).
A private license and private report are supplied to the local verifier:

    python -m scorpion.market_asset_license --report report.json --license permit.json --public-key PINNED_PUBLIC_KEY --audience AUDIENCE --product CAPACITY_COVERAGE --out aggregate.json

It validates audience, pinned report digest, exact product, time and
signature. Outputs only fixed aggregate coverage, with groups under five
suppressed. No identifiers, timestamps, marks, P&L, source digests or
unapproved product fields. This is not differential privacy; repeated
overlapping release differencing can leak small-group information. Audience
binding is not encryption or downstream access control. Copies can persist
after expiry. Before commercial hosting add independently approved data
rights, authentic customer identity, revocation, rate limits, anti-differencing
controls, audit and contract enforcement. No product permits redistribution.

## Integration and operations

The tested synthetic fixture uses paired markets, chronological decay,
displayed-depth scenarios, a declared missing-data policy and matched research
costs. Real normalized licensed data, independent source registry, audited
market regimes, paper fills and costs remain external prerequisites. Do not
confuse this offline research suite with a deployed continuously learning
worker or external execution authorization.
