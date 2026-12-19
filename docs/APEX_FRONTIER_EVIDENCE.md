# APEX fixed-horizon frontier and evidence envelope

Research only; additive to PR #20. No execution authority, model promotion,
automated signal publishing, authenticated exchange feed, or real P&L.

## Why a second replay model?

The original APEX exit-policy laboratory has an entry-relative horizon plus stop
and trailing policies. Comparing delayed entry at the same holding duration
changes the economic endpoint. That is useful for policy comparison but not an
isolated entry-timing experiment.

The frontier instead fixes the endpoint at original signal receipt + horizon.
All arms share the first eligible exchange event observed after that endpoint,
within the wait limit, if the quote path is usable. Entries use a later exchange
event observed after the decision, strictly before the endpoint. A fixed
endpoint is not a promised liquidation price. The path is stopless and should
not be confused with the original risk-managed replay.

Four predeclared arms, on equal initial point exposure:

- IMMEDIATE: entry after the configured subscriber decision delay.
- REVERSE: identical timing, opposite directional thesis; a weak negative
  control, not independent randomized evidence.
- DISPLACEMENT_GATE: compare the last strictly predecision midpoint against the
  last strictly pre-receipt midpoint. Refuse excessive favorable displacement
  or wide spread; missing snapshots are UNKNOWN, not deliberate abstentions.
- RETRACE: if the gate initially fails, wait in a bounded interval for the
  directional displacement to return within its frozen threshold and spread
  limit. Trigger and modeled fill occur on distinct observations. A failed
  search is called ABSTAIN only if the observation path supports this through
  its deadline; gaps or truncated data produce UNKNOWN.

A delay that exhausts the fixed horizon is WINDOW_EXPIRED and remains unknown
in comparisons; no post-horizon fill is inferred. This conservative convention
does not assert a realized return for an unexecutable delay.

## Exact economic attribution

All Frontier economics fields ending in 2 are twice US cents, not cents. Divide
by two to obtain cents. This representation supports half-tick midpoint costs
without rounding, even for MES.

For the modeled paired entry and exit, net2 = entry_to_exit_mid2 -
entry_crossing2 - exit_crossing2 - fees2. The crossing terms include the specified
adverse tick stress, while fees use the explicit per-side contract fee.
The code also computes the identity directly from modeled bid/ask prices.

Separate descriptive source-to-receipt and receipt-to-entry midpoint movements
are emitted when snapshots are available. They are not added again to realized
net; they describe information travel and price displacement in the interval
before modeled execution. Missing pre-source quotes do not produce invented
displacement. Worst/best marks use observed executable quote snapshots only;
they are not a bound on between-quote losses.

## Finite-roster partial identification

The evidence envelope contrasts same-source arms and matched delays, stresses,
and mini/micro expressions. A reverse contrast means thesis minus reverse.
Other comparator names specify the subtraction orientation. Each contrast has
its own fixed denominator and distinguishes nondirectional out-of-scope signals,
matched outcomes, and eligible unknown pairs.

For a declared clip cap C (in US cents), the estimand is the *clipped* paired
difference in [-2C,+2C] in twice-cent units. Each observed contrast is clipped
and each unknown eligible contrast contributes the full interval. If K is the
observed clipped sum, M is unknown count and N is the eligible roster:

    lower = (K - 2*C*M) / N
    upper = (K + 2*C*M) / N

These exact numerator/denominator pairs bound only the fixed-roster clipped
estimand. They are not confidence intervals, natural P&L limits, loss forecasts,
or estimates of future performance. Raw matched sums and clipping counts allow
reviewers to see what the clipped endpoint conceals.

Whole UTC-calendar days are deleted one at a time and the worst resulting lower
bound is retained; unknown observations stay bounded. UTC days are not exchange
sessions, and this is a concentration diagnostic, not proof of independence.
A minimum matched-day requirement and a positive lower bound still cannot
authorize promotion. Independent prospective evaluation, exchange-session/event
clustering, multiplicity correction, null controls, and frozen preregistration
remain necessary for statistical qualification.

## Normalized capture gate

The alternate tape input schema accepts an explicit one-stream-per-contract
manifest and nanosecond frames. Sequence identifiers are the contract of a
future audited capture adapter, not inferred exchange sequence numbers.
Actual CME sequencing may cover a multiplexed channel and needs a separate
native adapter with full sequence accounting before filtering.

The audit refuses missing/duplicate sequences, reordering, inconsistent
registry windows, explicit GAP and WITHDRAW records, and collisions after
conversion to millisecond replay precision. Event time is rounded down;
receipt time is rounded up (never earlier or artificially fresher). A blocked
capture returns the digest-bound audit without running any replay. No partial
cleaned tape is handed to the strategy layer. Declared sequence completeness is
only internal consistency, not independently authenticated capture completeness;
a v1 normalized quote file still bypasses this optional capture gate and must
not be called native verified evidence.

## Opt-in CLI input

Use the previous pinned private plan and tape workflow. Add the following optional
objects to the plan (illustrative synthetic values, not recommended thresholds):

    "frontier_policy": {
      "max_displacement_ticks": 3,
      "retrace_wait_ms": 30,
      "max_spread_ticks": 3
    },
    "envelope_policy": {
      "clip_cents": 10000,
      "minimum_utc_days": 2
    }

For normalized nanosecond admission, the tape object has
schema = scorpion.apex-capture.v1, authority = RESEARCH_ONLY, streams, frames.
A stream has identity, symbol, first_sequence, last_sequence, start_ns, end_ns.
Each frame has stream, sequence, event_ns, received_ns, kind and (QUOTE only)
bid, ask, bid_size, ask_size. Prices are integer ticks.
A blocked capture produces report=null and capture_admission with blockers.
Presence of a capture admission report is not proof of market-data licensing,
provider identity or source authenticity.

## Computational scope

Original replay now uses per-symbol received-time indexes to slice each
bounded horizon and charges actual candidate-window quote visits to its work
budget. A differential test compares each sliced result to a full-tape replay,
and a sparse-window test uses a synthetic roster for which the former global
tape-length times roster cutoff would have rejected the work. This does not
claim a production speedup; performance requires matched workload measurement.
Frontier similarly budgets only relevant indexed windows.

## Remaining external qualification

1. Capture real native definitions, clock provenance, raw packet/sequence
   accounting and session/roll/holiday definitions in an independently reviewed
   licensed adapter. No synthetic tape is eligible as empirical evidence.
2. Admit MFF message revisions and cancellation truth; do not retroactively
   suppress originally actionable signals. Add exact subscriber receipt clocks.
3. Separate entry timing from source signal validity and actual options delta,
   gamma and vega, and compare matched executable returns with risk constraints.
4. Add independent time and direction placebos, predeclared evaluation cohorts,
   cluster-aware inference and multiplicity controls.
5. Only then use a separately authenticated futures paper venue and independent
   reconciliation. No promotion or order authority exists in these modules.
