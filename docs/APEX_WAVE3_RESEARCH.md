# APEX Wave III — revision truth, response surfaces, placebos, cross-index features and concurrent risk

This is an offline research extension of PR #20. It does not authorize
orders, deployment, strategy promotion, publishing, or funded-account claims.
Every new module operates on frozen normalized inputs. No external market
data or historical alpha was used in its tests.

## 1. Revision truth

The original receipt-time signal roster remains intact. A material edit or
cancellation invalidates the original thesis at the revision receipt time,
not at the earlier source event time. Nonmaterial edits leave it active.
A replacement thesis must be a distinct independently admitted experiment.

The separate revision-aware immediate arm distinguishes:
- invalidation before the decision: deliberate no-entry;
- invalidation after the decision but before modeled fill: canceled hypothetical
  entry (not evidence a real broker could cancel the in-flight order);
- same-receipt-time decision/fill and revision: clock ambiguity, unknown;
- invalidation after entry but before the fixed horizon: queue an exit on a
  subsequent exchange event and receipt, with all quote-path checks retained;
- after the fixed horizon: no hindsight repricing of the queued exit.

Declared coverage is required for every original signal, including signals with
zero revisions. Missing coverage is not proof of unchanged history. Sequences
must be complete as declared, and source and receipt clocks must be ordered.
The input declaration is not an independently authenticated Discord event log.
The revision report is a secondary counterfactual and never alters the baseline.

## 2. ECHO: common-cohort response surface

Ordinary delay comparisons can compare different sets of signals when delayed
entries fail to execute. ECHO computes a fixed intersection of signal IDs with
known modeled outcomes across all configured delay and cost-stress cells for
each root/arm. The intersection may be empty and is not silently replaced by a
more convenient pairwise cohort.

For each grid cell it returns exact twice-cent aggregate net, change versus
zero delay at fixed stress, change versus zero stress at fixed delay, and the
difference-in-differences interaction:

    Y(delay,stress) - Y(0,stress) - Y(delay,0) + Y(0,0)

This interaction is descriptive, not causal identification. Separately it
preserves each full eligible roster via clipped missing-pair envelopes, using
the same finite-roster convention as the previous APEX evidence envelope.
A first observed half-level crossing is emitted only for a positive common
zero-delay/zero-stress aggregate and an observed delay point. No interpolation,
fitted half-life, exponential law or statistical significance is claimed.
Nonmonotonicity is explicit. The common cohort is conditional on outcome
availability and must not be interpreted as the entire population.

## 3. PHANTOM: predeclared time-shift negative controls

Use fixed signed, nonzero time offsets and a single already-declared delay/stress
cell. Preserve the original side and equal initial point exposure. Shift source
and receipt clocks together, and replay the same fixed-horizon immediate arm
against the dated contract. Identical shifted tapes must yield zero contrast.

Controls are refused if the shifted source/horizon tail crosses the original UTC
calendar day, resolves a different maturity, overlaps any original signal window
(including other underlyings), or lacks complete quote evidence. All attempted
offsets are retained; contamination and missing evidence widen the clipped
envelope. Original-minus-placebo is a descriptive contrast. Controls may overlap
one another, are not randomized and may share market shocks. UTC days are not
exchange sessions. Same-session matching, independently preregistered random
controls and cluster-aware inference remain future qualification requirements.

## 4. GRAVITY: cross-index predecision confirmation

Uses matching dated NQ and ES full-size books within the feature window,
strictly pre-cutoff receipt snapshots and exact midpoint return ratios
(change in midpoint / starting midpoint). This prevents comparing unlike
index-point moves directly. No future book event is used for gate classification.

The feature category is BOTH_ALIGNED, PRIMARY_ONLY, PEER_ONLY, NEITHER or
FEATURE_UNKNOWN. A missing or stale peer must not be called disagreement.
Report three frozen gates (primary, peer, both) on the original immediate
fixed-horizon baseline; unknown baseline or feature evidence contributes to the
full-roster clipped interval. The feature compares endpoints, not proven
continuity of every intervening update. Correlated confirmation is not
independent information. No causal lead/lag, order flow, price discovery,
actual ETF/constituent data or predictive efficacy has been established.

## 5. TITAN: concurrent marked-equity stress

The earlier funded barrier diagnostic handles only sequential nonoverlapping
positions. TITAN constructs a fixed hypothetical portfolio using one declared
arm, delay, stress, and mini or micro expression for each directional signal.
It refuses an incomplete outcome roster rather than silently removing failed
or unavailable positions.

Each modeled entry and exit is bound to the quote receipt timestamp, and
roundtrip economics are independently reconciled in twice cents. On the union
of all relevant quote timestamps, group simultaneous receipts, aggregate actual
modeled exit/entry flow by contract and side, and check available displayed
quantity. Then compute marked liquidation value of all open positions using
strictly available, sufficiently fresh books. Gross liquidation capacity
includes same-side executed flow at that timestamp. Opposite positions are
not netted to evade depth constraints. Concurrent-position limits and fixed or
marked-peak-trailing illustrative loss floor are evaluated. The report contains
first observed modeled breach, maximum simultaneous positions, marked drawdown,
closed P&L and an ordered mark trace; an unknown path never establishes survival.

This is a diagnostic of modeled snapshots, not an intraday liquidation guarantee.
Simultaneous updates are treated as an end-of-group snapshot, so intragroup and
between-quote losses may be missed. Last known displayed size is not an actual
liquidity guarantee; no queue, partial execution, cross-margin, real account
rules, broker liquidation or payout logic is modeled. A capacity violation
refuses the remaining path. The assumed portfolio is not a recommendation.

## CLI and schemas

All additions opt in using the existing private pinned plan JSON; the first
four frontier-dependent diagnostics require frontier_policy. Example fields
below are synthetic fixture parameters, not trading recommendations:

    "echo_policy": {"clip_cents": 1000}
    "phantom_policy": {"offsets_ms": [200], "delay_ms": 0,
                       "stress_ticks": 0, "clip_cents": 1000}
    "gravity_policy": {"lookback_ms": 20, "threshold_bps": 1,
                       "delay_ms": 20, "stress_ticks": 0, "clip_cents": 1000}
    "titan_policy": {"size": "MINI", "arm": "IMMEDIATE", "delay_ms": 0,
                     "stress_ticks": 0, "loss_cents": 10000,
                     "trailing_marked": true, "max_concurrent": 10}
    "revision_ledger": {"coverage": [{"signal": "call-1", "last_sequence": 1,
                                     "through_ms": 200}],
                        "events": [{"signal": "call-1", "sequence": 1,
                                    "event_ms": 120, "received_ms": 125,
                                    "kind": "CANCEL"}]}

Reports include input and policy hashes and individual rows. Digests verify
internal identity, not upstream authenticity. The CLI constructs fresh reports
from pinned input; calling a diagnostic directly with a fabricated but rehashed
report is not an independently trusted evidence workflow. A blocked capture
still produces no replay or downstream research report.

## Verification and empirical next steps

Synthetic regressions cover revision order and coverage, delayed revision receipt,
same-clock ambiguity, future-edit invariance, common-cohort attrition, exact
interaction arithmetic, contaminated time controls, identical shifted-tape
equality, cross-index future perturbation, missing peer data, overlapping
exposure limits, aggregate depth reuse, exact net reconciliation, and CLI opt-in.

Next: native licensed MFF/CME receipt evidence and exchange sessions, authenticated
revision sequence and capture manifests, predeclared independent out-of-sample
cohorts and time controls, actual ETF/options decomposition, and separate
authenticated futures paper-venue reconciliation. None of these are granted
by this PR.
