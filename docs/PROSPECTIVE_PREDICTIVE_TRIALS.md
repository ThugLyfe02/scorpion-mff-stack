# Prospective probability calibration and execution-aware prediction research

This is an additive, **research-only** plane over the independently verified
registered campaigns. It does not modify the campaign verifier, hot order
path, risk policy, broker authority, or base midpoint benchmark.

## Research recipe

The existing settlement timer also runs `predictive-trials`. For the next
registered window within 24 hours, it finds the most recent compatible sealed
discovery campaign with disjoint New York session dates. Pipeline, data source,
policy, requirements, producer and verifier fingerprints must match. It divides
that campaign into an earlier training set and later validation days (at least
three validation days). All original signals remain in the denominator.

Training minimum: 60 matched predictions, four days, 90% coverage and both
labels. Validation: 30 matched predictions, three days, 90% coverage, both
labels. The three fixed candidates are a regularized intercept, momentum
calibration and contextual calibration with bounded spread, original hypothetical
side, interaction and quote-count features. They use deterministic session-balanced
ridge logistic regression. The recipe and code are hashed. The model must
improve descriptive worst-case session-balanced paired Brier scores against
both the original momentum output and neutral probability by at least 0.002,
with positive leave-one-session-out lower bounds. No statistical significance
or true trading edge follows.

One challenger (or explicit no-challenger result) is frozen before the future
window. Neither new data nor a better holdout candidate may change this plan.
Training selection and model fitting are independently replayed at settlement.

## Actual pre-horizon receipts

Deploy the staged `scorpion-prediction-worker.service` separately, after the
operator has approved the research host and registered campaigns. It polls
bounded batches of committed cases, using a durable cursor and an indexed case
query; idle iterations do not rewrite the ledger. It makes no network or broker
calls. It computes only from the original case, signal and causal opening
quote. A forecast is appended, then a separate local-clock receipt proves
that append had completed. Both must precede the earlier of the direction
horizon or signal reception + 5 seconds. A missed or interrupted receipt is
not manufactured during settlement. Recent history may be drained on a new
worker; expired cases never acquire forecasts.

The 5-second fixed reference is a displayed-depth quote-crossing model, not
an order. A probability above 0.65 for the original signal side yields a
research follow flag; otherwise abstain. The worker cannot reverse an order,
send an order, or acquire capital authority. At settlement compare the flag
policy against always-follow on that **same fixed cell**. Paired and absolute
modeled opportunity values are clipped at ±50 bps; missing values use
worst-case bounded intervals. If both policies follow exactly the same
unsupported action, the relative difference is zero, but absolute value
remains unknown and coverage does not improve. A missing actual forecast is
not an intentional abstention.

Holdout minima: 60 paired directional observations, five matched days and
90% coverage. Direction and economics gates are distinct; economic checks
also require sufficient grid coverage/session support, positive bounded
policy value, positive relative improvement, robustness to leaving one
session out, and nontrivial issuance. All completed results are retained,
including direction-only or failed replication, and reported in evidence
room summaries with plan/evidence IDs, model family, forecast/receipt counts,
Brier comparators, directional issuance, capped execution bounds and gates.
The room checks plan/forecast/receipt/result linkage and receipt-count
conservation; it discloses no raw signals or model coefficients. Local receipts are not externally trusted timestamps; the
separate witness/host setup is still required. No actual fill, causal
latency claim, P&L or live strategy authorization.

Run manually for an existing research lake:

```sh
scorpion-compound-ops predictive-trials --lake /var/lib/scorpion-research/evidence.sqlite
scorpion-compound-ops prediction-worker --lake /var/lib/scorpion-research/evidence.sqlite \
  --stop-file /var/lib/scorpion-research/STOP --iterations 0 --interval 0.1
```

The existing STOP file applies. Preserve original producer, trial and
verifier versions to settle frozen work; incompatible evidence fails closed.
Both direction and execution-positive controls are intentionally synthetic,
including an adverse regime inversion and late forecast test. These are
software behavior tests, not estimates of attainable market returns.
