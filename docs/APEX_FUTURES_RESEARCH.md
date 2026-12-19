# APEX futures research — development-only milestone

This is a deliberately isolated successor to PR #19, not an alternative order
engine. It consumes explicit normalized signal and quote inputs. Nothing here
subscribes to feeds, publishes to Discord, authorizes paper orders, trades live,
changes frozen options policies, or automatically selects a winning strategy.

## Why this experiment is worth doing

A QQQ directional thesis can potentially be expressed through NQ or MNQ, and SPY
through ES or MES. A volatility or unknown thesis is not automatically transferable.
The first question is whether the same directional thesis survives executable
prices, observed dissemination delay, fees, contract granularity and stop-path
dependence. The second is whether a predecision filter improves paired net results
without hiding missing data. Neither question is answered by gross volume.

CME contract reference links:

- https://www.cmegroup.com/markets/equities/nasdaq/e-mini-nasdaq-100/specs.html
- https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100/specs.html
- https://www.cmegroup.com/markets/equities/sp/e-mini-sandp500/specs.html
- https://www.cmegroup.com/markets/equities/sp/micro-e-mini-sandp-500/specs.html
- https://www.cmegroup.com/trading/equity-index/rolldates.html

All four tick increments are 0.25 index points. Per-tick USD value is NQ $5,
MNQ $0.50, ES $12.50, MES $1.25. Thus ten micros and one mini in the same maturity
start with identical point exposure, but not identical fees, depth or exit choices.

## Modules and runnable workflow

- `apex_futures.py`: integer tick/cent economics, explicit matched maturity
  resolution, signal eligibility, receipt-causal top-of-book event simulation,
  HOLD, SPLIT, TRAIL, SPLIT_TRAIL, delays and per-fill slippage stress grid.
- `apex_entry_lab.py`: optional predecision spread/depth, displayed imbalance,
  momentum confirmation and bounded-momentum/exhaustion-avoidance hypotheses.
  Fixed thresholds only; no search over thresholds or deployment.
- `apex_funded.py`: single-arm chronological fixed or closed-trade trailing barrier
  diagnostic (not a verified prop-firm account or intraday trailing drawdown).
- `apex_futures_cli.py`: SHA-256-pinned offline JSON input and private no-overwrite
  output; report binds canonical plan/tape/rows and original source bytes.
- `tests/test_apex_futures.py`: synthetic deterministic contract, economics,
  abstention, gap, latency, size, barrier, hash and causal filter regression tests.

Run with the installed package on a trusted private workspace:

```sh
python -m scorpion.apex_futures_cli \
  --plan /private/apex-plan.json --plan-sha256 PLAN_HASH \
  --tape /private/apex-tape.json --tape-sha256 TAPE_HASH \
  --out /private/apex-report.json
python -m pytest tests/test_apex_futures.py
```

Never commit private market data, Discord messages, raw credentials, source
archive pins, or private reports to this public repository. The CLI verifies
bytes against externally supplied hashes; hashes are not signatures, attestations
of lawful data use, proof of chronology, or proof of plan preregistration.

### Input contract

Plan object: `schema: scorpion.apex-plan.v1`, `authority: RESEARCH_ONLY`.
All clocks are normalized UTC integer milliseconds; no timestamp is inferred.
Provider events and actual receiver clocks must be independently reconciled.
Fields:

- `signals`: unique identity, underlying (QQQ/SPY), side (+1/-1), kind
  (DIRECTIONAL/VOLATILITY/UNKNOWN), event_ms, received_ms. Fixed roster includes
  invalidated and untransferable signals; upstream revisions are not yet modeled.
- `contracts`: root, normalized dated symbol (e.g. MNQH2027), start_ms inclusive,
  end_ms exclusive, fee_cents per contract per side. Active windows are supplied
  by the operator and must be independently sourced from listed definitions,
  session calendars and a point-in-time roll policy. No inferred exchange hours,
  no continuous price, no synthetic stitching, no trade crossing a roll.
- `delays_ms`, `stress_ticks`: sorted unique integer grids, each beginning at 0.
  Maximum eight in each. Stress is an adverse tick shift on every modeled fill.
- `horizon_ms`, `max_wait_ms`, `max_age_ms`, `max_gap_ms`, `stop_ticks`,
  `target_ticks`, `trail_ticks`: explicit bounded policy parameters.
- Optional `entry_gate`: lookback_ms, max_spread_ticks, min_depth, imbalance_bps,
  momentum_ticks. Must be pinned with the plan before evidence analysis.

Tape object: `schema: scorpion.apex-tape.v1`, `authority: RESEARCH_ONLY`,
`quotes` array of symbol, event_ms, received_ms, bid, ask, bid_size, ask_size.
Bid/ask integer ticks (not index points); size integer contracts. Per-symbol
events and receipt times must be strictly ascending. Sub-millisecond events
must not be silently collapsed or invented. This first adapter does not support
multiple same-ms updates; use an audited normalization or extend to ns + sequence.
No trade bars, midpoint-as-fill, continuous contracts, crossed books, invented
fees, or missing depth assumptions are accepted.

## Interpretation

A hypothetical order enters on a postdecision exchange event observed after the
decision, at ask for a long or bid for a short, subject to size and time bounds.
Stops/targets are decisions, modeled fills use a later quote and can be worse
than trigger price. The horizon is measured from entry, so a delay scenario
changes the evaluation window as well as entry price. Distinguish this from a
future fixed-signal-horizon experiment.

The micro SPLIT arm sells half at target, and SPLIT_TRAIL additionally uses a
peak-based trailing trigger. The same split arms on one mini are inapplicable.
HOLD keeps a fixed stop and horizon; it does not mean indefinite holding.
The model imposes the same initial exposure for full and micro contracts.
No fill price is guaranteed; top-of-book size is indicative, ignores queue
priority, hidden liquidity, venue latency and repeated consumption, and can
disappear. Intratrade marks only sample admitted quotes. Results cannot establish
real execution costs, fills, margin loss limits or account survival.

All planned cases remain in the roster. Report per-cell modeled count and net
sum are conditional on an observed complete path. Paired delta vs full-size HOLD,
vs same-root HOLD (isolate exit policy), vs zero added delay, and vs zero
added stress each reports its own matched count.
A missing result is null, not a zero return. Do not compare two conditional sums
with different denominators. Entry gate abstention is zero exposure, but the
paired contrast still requires an observed baseline. Unknown features are not
classified as abstentions. Imbalance is displayed depth, not order-flow imbalance.
Do not select the apparent best arm from these in-sample diagnostics.

Barrier models stop at the first modeled loss violation or closed profit target.
Unknown or overlapping paths cannot be counted as successful evaluations.
They exclude simulated-vs-live account differences, daily limits, payout,
consistency, intraday trailing, gaps between quotes and simultaneous exposure.

## Next research gates before any external qualification

1. **Native evidence admission:** private MFF message/event/revision ledger with
   source/receipt timestamps and directional labels, and Databento CME GLBX.MDP3
   licensed quote/definition data with raw-byte pins, exchange sequence,
   withdrawal/gap markers, ns timestamps, holiday sessions and delivery receipts.
   Historical data used for discovery is not independent holdout evidence.
2. **Transfer attribution:** compare actual option quotes and dated futures
   quotes under synchronized clock bounds; separate delta, gamma, vega, carry,
   ETF tracking and actual subscriber latency. Match exposure and risk, not
   option premium and futures gross notional.
3. **Entry falsification:** paired random-time and direction-placebo controls,
   pre-registered windows, session-conditioned sample weights, event-clustered
   standard errors, block resampling and multiple-testing correction.
4. **Order-flow and basis:** walk-forward order-add/cancel imbalance, queue
   depletion/replenishment and causal lead/lag prediction beyond data-feed races;
   point-in-time financing/dividend estimates and basis residual controls.
5. **Runner research:** compare fixed and volatility-scaled trailing policies,
   delayed breakeven, time stops, micro/full sizing, market regimes and cost
   stress. Use frozen policies and independent prospective evaluation.
6. **Funded account evidence:** versioned official rule snapshots, independently
   reviewed intraday trailing and loss limit behavior, permitted contracts,
   shared exposure reservation, realized costs, account-specific restrictions.
7. **Paper qualification only:** use an independently authenticated futures paper
   venue, reconciliation, durable order state, risk policy, operator activation,
   and independent custody. Existing MFF equity authority is unchanged.
8. **Commercial controls:** separate Discord shadow delivery, measure subscriber
   latency and missing/invalidation notices, obtain market data redistribution
   rights and regulatory review before publishing actionable paid signals.

A profitable strategy may fail all of these checks. No observed profitability
or ROI is claimed by this milestone.
