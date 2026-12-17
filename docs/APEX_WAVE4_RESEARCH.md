# APEX Wave IV — transferable exposure, queue uncertainty and strategy qualification research

This extension is offline only. It does not authorize orders, publication,
strategy promotion or account activation. It uses normalized, private,
hash-pinned inputs; it does not fetch vendor data. No real alpha, return,
firm-rule compliance, or fill probability has been established.

## TRANSFER: local option attribution

For one declared long standard 100-share QQQ/SPY call or put per original
directional signal, consume ordered same-instrument snapshots with aggregated
endpoint event and receipt clocks. Strictly pre-receipt and pre-fixed-end
snapshots must be fresh. The end observation must follow the decision; expiry,
changed identity, stale or missing evidence and direction mismatch are explicit.

Using initial Greeks, spot cents/share change ds, IV basis-point change div,
and elapsed event milliseconds dt, compute rational cents per contract:

- delta = 100 * delta_ppm * ds / 1e6
- gamma = gamma_ppm_per_dollar * ds^2 / 2e6
- vega = vega_cents_per_vol_point * div
- theta = 100 * theta_cents_per_day * dt / 86400000
- residual = 100 * premium_change_cents - sum(components)

All five components reconcile exactly. Directional and residual shares use
the absolute mass of components including residual, not a fragile division by
net P&L. The descriptive category uses signed observed-premium agreement with
the delta contribution and configured share thresholds. This is retrospective:
the classification must never become a feature at the original decision.
Reported futures net is separately modeled mini IMMEDIATE, zero delay and
stress; it is NOT exposure-matched to the option or evidence of hedge accuracy.
Option quotes/Greeks are user-supplied aggregate observations, not independently
validated calculations. No adjusted contracts, multi-leg options, executable
option pricing, volatility surface, cross-Greeks, interest sensitivity, or
financing model. Differences go into residual. No raw market data is committed.

## QUEUE: stationary-price passive-entry scenarios

The declared per-symbol print interval and count require local contiguous
sequences, nondecreasing event and receipt clocks, and a dated contract. Zero
prints is a declaration, not independent proof. A missing coverage interval
is unknown. A distinct positive modeled insertion latency and fixed wait are
required; strict receipt and event timing prevents crediting pre-arrival,
equal-insertion or equal-expiry prints.

The predecision passive-side price must remain best throughout the observed
window; freshness and quote cadence are checked. Opposing aggressor volume at
the exact passive limit is counted; no credit for quote touches, disappearing
size, other prices or cancellation. Two explicit scenarios:
front=min(quantity, volume); displayed-tail=min(quantity,max(0,volume-ahead)).
Ahead is the most recent displayed size strictly before modeled insertion.
These are not rigorous real-world fill bounds: hidden orders, replenishment,
modification priority, exchange matching algorithms, hypothetical market
impact and broker acknowledgment are unobserved. No queue-derived P&L or
passive-fill claim. Native MBO, trades and independently verified capture
sequence are required for queue reconstruction. The existing BBO model remains
a separate aggressive execution scenario.

## STRATEGY LAB: sessions, selection, policy regret and portfolio constraints

Explicit (UTC milliseconds) nonoverlapping session/regime windows are supplied
by the operator. This is not a hard-coded CME calendar; holidays, DST, early
closes, and exchange breaks must come from a verified calendar externally.
Whole conservative signal-to-possible-exit windows must be covered by a single
declared regime segment. Unmapped, missing and purged cases remain on the
roster. A chronological split and embargo separate TRAIN and HOLDOUT. Full
possible entry/exit time windows crossing the split are purged. Session IDs
shared across train and holdout are also purged. Session labels are asserted
by inputs; no proof of independence or of advance registration is claimed.

Predeclared candidate identities combine MINI/MICRO, fixed entry arm and
delay. BASE is immediate mini, equivalent point exposure (10 micros vs 1
mini), same stress and fixed-signal horizon. Separate exit-policy contrasts
use the original entry-relative replay, same root, same entry configuration
and HOLD comparator. Split policies on one mini are inapplicable.
The fixed-signal and entry-relative horizons are never pooled.

A candidate must have positive clipped TRAIN contrasts in **every** declared
stress cell, adequate matched observations and mapped sessions, positive
leave-one-session-out lower bounds, and a complete TITAN training risk path
with no observed breach (or an explicit no-modeled-positions result).
Unknown pairs are conservatively included at the clipped contrast floor,
not dropped or assumed zero. The maximin training candidate is selected by
the worst of the full and leave-one-session lower means across stresses.
Exact rational comparisons and deterministic name tie-breaks are used.
No winner means BASE is a diagnostic fallback, not approval to trade.
Abstention-only candidates can be useful relative comparisons but are not
evidence of a profitable trading strategy. Unmapped training coverage blocks
capital qualification. Constraint checks use configured illustrative loss and
concurrency thresholds, not verified prop firm rules. Maximin ranking does
not optimize raw profit or guarantee survival. It compares finitely many
pinned entry arms, not a search over unrestricted parameters.

Holdout summaries evaluate the fixed selected candidate (or BASE) on every
stress cell. TITAN then checks only BASE and the selected candidate on the
full holdout roster, with no reselection. Missing/unmapped holdout coverage
blocks capital checks. Hindsight best-arm regret is emitted only for complete
all-arm observations and is an unattainable oracle diagnostic, not an entry
policy. Genealogy uses within-family, partition- and stress-specific matched
outcomes to report sign agreement, improvement-sign agreement and exact
centered covariance/variance numerators. It measures dependence, not causal
lineage; zero variance is not evidence of independence. Disclosed exploratory
holdout rows (including regret, genealogy and alternative regime contrasts)
consume this holdout for future research. A new independently sealed dataset
is needed for subsequent qualification. Neither selection nor test success
can grant promotion authority.

## CLI opt-in schemas

Existing plan schema and authority are unchanged. The three optional objects
below are within the private pinned plan JSON. Transfer and strategy lab need
frontier_policy. The queue study also works with the existing normalized tape.

    "option_transfer": {
      "policy": {"max_age_ms": 10, "min_direction_share_bps": 8000,
                 "max_residual_share_bps": 1000},
      "observations": []
    }
    "queue_study": {
      "policy": {"delay_ms": 0, "wait_ms": 30, "insertion_latency_ms": 2},
      "coverage": [], "prints": []
    }
    "strategy_lab": {
      "policy": {"split_ms": 1500, "embargo_ms": 10, "clip_cents": 10000,
                 "minimum_train_sessions": 2, "minimum_train_matched": 2,
                 "loss_cents": 5000, "trailing_marked": true, "max_concurrent": 4},
      "windows": [{"session": "session-0", "regime": "OPEN", "start_ms": 1, "end_ms": 400}],
      "candidates": [{"name": "GATE", "size": "MINI",
                      "arm": "DISPLACEMENT_GATE", "delay_ms": 20}]
    }

The numbers are artificial test inputs, not suggested trading settings.
Blocked capture returns null downstream reports, including these additions.
Reports retain inputs/policy digests. These are integrity identities, not
authentication of their upstream sources. Direct callers can construct
self-consistent fabricated reports; the CLI constructs fresh replay reports
from its pinned inputs rather than trusting caller-provided result artifacts.

## Synthetic demonstration (zero stress, not historical market data)

The intentionally adversarial three-signal fixture gives the candidate GATE
two training abstentions versus BASE's two modeled losses and one holdout
abstention versus BASE's modeled gain. Exact cents:

| Partition | Signals | BASE P&L | GATE P&L | Difference |
|---|---:|---:|---:|---:|
| Train | 2 | -148.00 dollars | 0 | +148.00 dollars |
| Holdout | 1 | +26.00 dollars | 0 | -26.00 dollars |

No candidate trade was executed in this fixture. The selected gate fails to
outperform in holdout; mutation of future observations does not change the
training selection. Another fixture makes MICRO cheaper than MINI and shows
a positive relative candidate excluded under a modeled loss barrier.
Queue scenarios distinguish front and tail without asserting a fill.
These results establish behavioral regression invariants, not ROI, sample
significance, loss probabilities or live trading suitability.

Primary background:
- CME Group, Options Premium and the Greeks:
  https://www.cmegroup.com/education/courses/option-greeks/options-the-greeks-options-premium-and-the-greeks
- Databento, Market by Order: https://databento.com/microstructure/mbo
- Databento, Market by Price: https://databento.com/docs/schemas/mbp-1

## Next empirical gate

Obtain entitled OPRA/ETF snapshots and timestamped Greeks with provenance,
native CME dated contract capture (including MBO/trades when available),
verified exchange calendars, authenticated MFF revisions and original receipt
times, actual account-specific rules, and independent paper venue evidence.
Freeze split, source roster and experiment policies before opening evaluation
data; replay under reproducible runtime and measure capture integrity, matched
sample counts, net outcomes, survival and calibration. Report missingness,
multiple comparisons and temporal clustering; do not promise returns. APEX
cannot submit orders or promote strategies.
