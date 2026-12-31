# Governed research admission and epistemic memory

The settlement service now runs `research-admission` in place of the three
unmediated prospective family schedulers. Each original family CLI command
routes through the same controller. Existing frozen plans and campaign verifier
recipes are unchanged; incompatible historical plans are explicitly listed for
a pinned worker. No broker, order, risk-limit, or promotion authority is added.

## Cohort admission

Each registered future campaign obtains one immutable admission disposition
inside the lake's SQLite write transaction. Different families can share that
cohort, but are dependent research attempts. A distinct overlapping market
window is quarantined conservatively even when its source differs. Legacy
plans occupy their windows and are retained. Adjacent half-open windows are
permitted. A retry returns the original disposition, even after the deadline.
The reservation is deliberately separate from the expensive model fit: a crash
may leave a reserved cohort without a plan, which is safe and retryable until
the original deadline. Direct low-level Python freeze calls are not a security
boundary; inventory identifies unmediated plans and plans after quarantine.
Use the mediated service and restrict database/worker write access operationally.

## Evidence and replication

The evidence room derives exact recipe/scope/status memory from the immutable
lineage and retains failed gates and failure signatures with distinct holdout
counts. It does not infer economic equivalence from hashes or claim that
distinct market windows are statistically independent.

The `direction-replication` settlement step replays original receipted forecasts
and emits a model-blind packet (ordinal sessions, baseline probability, forecast
probability, label; no instruments or original implementation). An independent
arithmetic implementation computes matched Brier losses and session-balanced
identification bounds, including missing receipts and labels. Its result and
packet commitment are bound to the original score. This is not independent
model discovery, a separate-host attestation, or externally verified market truth.
A disagreement must be reviewed; no parameter, model, or capital is promoted.

## Compute review

`scorpion-compound-ops research-novelty-budget --lake PATH --proposals FILE
--budget-cents 1000` ranks exact family/scope/recipe proposals by bounded
operator-estimated opportunities per quoted cent, discounted by prior distinct
cohort attempts. Each proposal specifies family, scope_hash, recipe_hash,
cost_cents and opportunities. Duplicates and invalid estimates fail closed.
This does not run a paid job, claim information gain, or override existing
budgets. Genuine new out-of-sample replication remains eligible.

Enable the updated service only in the research worker after CI and operator
review. Observe pending reservations, foreign recipe backlog and score coverage;
no installation or market data access is implied by the source changes.
