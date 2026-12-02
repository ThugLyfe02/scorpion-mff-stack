# Fixed-plan paper research diagnostics

`paper-research-diagnostics` connects existing signed paper outcomes, execution
costs and optional round-trip evidence to the research questions that matter:
how quickly a quoted opportunity decays, what happens after observed fills,
whether an execution forecast improves on a frozen reference, and whether cash
returns survive a fixed benchmark adjustment. It never sends orders, writes an
execution policy, trains a money-path model, or authorizes promotion.

## Evidence and plan

The command rebuilds the original `paper-session-cohort.v1` evidence using its
existing pinned trust and cost policy, dual signatures, original journal, and
source hashes. It does not deserialize a caller's claimed numerical report.
Every elapsed exchange session stays in the denominator, including invalid,
missing, censored, and independently covered empty sessions. Existing cohort
cross-session order, fill, revision, call and artifact reuse checks remain active.

Before the first cohort session opens, independently retain the exact bytes and
SHA-256 of a plan such as the following. Values are schema examples, not approved
parameters or actual observations:

```json
{
  "schema": "scorpion.paper-diagnostics-plan.v1",
  "authority": "RESEARCH_ONLY",
  "cohort_sha256": "EXTERNALLY_PINNED_COHORT_HASH",
  "registered_ts_utc": "2026-12-04T21:00:00+00:00",
  "delay_seconds": [0, 1, 5, 15, 30],
  "markout_seconds": [1, 5, 30, 60],
  "horizon_seconds": 90,
  "max_quote_age_ms": 2000,
  "benchmark_ticker": "SPY",
  "benchmark_beta": "0.5",
  "embargo_hours": 24,
  "minimum_history_sessions": 5,
  "baseline_fill_probability": "0.25",
  "clip_bps": "1000"
}
```

Registration must follow the underlying cohort registration and precede its
first regular-session opening. The date field alone does not prove historical
custody; independently retain the plan hash before collecting results. A new
grid or benchmark coefficient is a new research plan and must not be selected
by the best result in an already observed cohort. The existing reserved-study
workflow remains the route to formal challenger qualification.

```sh
python -m scorpion paper-research-diagnostics \
  --plan /private/diagnostics.json --plan-sha256 PLAN_PIN \
  --cohort /private/cohort.json --inputs /private/session-inputs.json \
  --trust /private/trust.json --cost-policy /private/cost-policy.json \
  --as-of 2026-12-12T02:00:00+00:00 \
  --economic-inputs /private/economic-inputs.json
```

The optional economic index is the existing
`scorpion.paper-economic-inputs.v1` schema. Omit it when separately signed,
flat, fee-inclusive round trips have not been verified; economic intervals
then remain unresolved. The command prints canonical JSON and returns nonzero
when it reports blockers, including insufficient prior history. An unresolved
report is useful diagnostic output, not evidence to approve a strategy.

For v3 cost sources, also supply `--raw-inputs /private/raw-inputs.json` and
`--raw-inputs-sha256 RAW_INDEX_PIN`. This separately pinned index has schema
`scorpion.paper-diagnostic-raw-inputs.v1` and a `sessions` list. Each row contains
`session_date`, `outcome_draft`, `outcome_draft_sha256`, `fee_source`, and
`quote_source`, plus `coverage_source` when the v3 manifest declares a pinned
independent session-coverage attestation; relative paths resolve beside the index. The command calls the
same full original-source recompilation as `paper-verify-reviewed-costs`,
including frozen entry-draft verification, original venue archive, the explicit
fee statement and sealed receipt journal. Declared but altered originals fail.
Omitted originals retain `SIGNED_CONTENT_ONLY` provenance and the blocker
`raw_source_semantics_not_recompiled`. Merely naming a manifest v3 never sets
`raw_semantics_recompiled=true`.

Existing v1/v2 sources and the earlier `paper-research-closeout` command remain
available. With a v2 raw-input index, this command also reproduces the pinned
three-column fee CSV and seven-column quote CSV, verifies the original reviewed
outcome draft, and checks exact normalized-row equality. It reports
`RAW_CSV_ROWS_RECOMPILED_COVERAGE_ATTESTATION_ONLY`: row reproduction has a narrower
proof scope than the scoped v3 original-source and coverage replay. The v2 path
does not set `raw_semantics_recompiled=true` and cannot accept a coverage original
that its format never independently pinned. No existing v2 artifact is silently
reinterpreted as v3.

## Receipt-causal quote evidence

The existing cost export must bind a normalized v1, v2 or v3 cost-source artifact containing
the original ordered quote observations, event and receipt timestamps, and feed
invalidation records. Fingerprints and dual signatures bind the bytes. The
collector and reviewer remain responsible for source independence and the
truthfulness/completeness of receipt timestamps; a historical download timestamp
is not a contemporaneous receipt timestamp.

Marks use the latest received event at or before the target, subject to the
frozen age bound. A gap or withdrawal blocks fallback to an older quote. A
target after the independently observed-through cutoff is unresolved even if
the final earlier quote would otherwise appear fresh. A quote received after
the target never moves back in time. Missing market artifacts and legacy files
without quote history produce explicit blockers. Each session's quote index is
discarded after extracting needed outputs; bounds are 16 horizons per grid,
10,000 forecast candidates and 200,000 combined delay/markout rows.

## What each output measures

### Opportunity decay and half-life bracket

For each initial route and predeclared delay `d`, the report computes:

`10,000 × (midpoint at fixed terminal horizon − midpoint at d) / initial decision midpoint`.

This measures the remaining gross midpoint move on the observed path. It does
not assume an order at either price would fill. Values are clipped to the
declared support for the cohort aggregation; raw route values are retained.
Routes receive equal weight within a session and sessions receive equal weight.
Missing routes occupy the full declared interval. An independently covered
empty session contributes zero opportunity; an unobserved session does not.

A half-life result is only a bracket between two grid points: the earlier
point must be above half of the positive reference for every missing-data
completion and the later point below it for every completion. Otherwise the
report returns a specific unresolved/no-crossing status. It does not fit an
exponential curve, invent a sub-grid crossing, establish causal alpha decay,
or attach a confidence claim to this descriptive bracket.

### Observed-fill markouts and adverse selection

Only independently admitted filled orders supply fill IDs, quantities, prices
and timestamps. For each fill and fixed horizon, the report separates:

- Marked fill P&L: `quantity × (future midpoint − fill price)`.
- Post-fill midpoint movement: `quantity × (future midpoint − midpoint at fill)`.
- Adverse-selection cost: the negative of that midpoint movement for these
  buy-entry equity fills. A positive value means the price moved against the
  entry after execution; a negative value is retained as favorable movement.

These measures omit fees and exits by design and are labeled accordingly.
An unavailable mark is null; rejected, censored and unobserved orders do not
become zero fills. Markouts reveal the observed selection of filled orders;
they do not identify what unexecuted orders would have earned.

### Point-in-time fill forecast and realized forecast yield

The target is any positive fill within the existing trust horizon, separately
for INITIAL and CHASE candidates. The estimator is deliberately small: a fixed
Beta(1,1) shrinkage applied to equal-session empirical fill rates. It uses only
earlier sessions whose close is at least the frozen embargo before the target
decision. Within those sessions, labels must also have been independently
available by that cutoff. Same-session and future labels cannot enter.

The session denominator itself must also have been independently available by
the cutoff. `coverage_available_ts_utc` is the later of the original signed
outcome-review and signed cost/coverage-review timestamps. Both original exports
are rehashed against the verified reports before these times are used. A day
proved empty only later, or a day whose missing role is revealed only later,
contributes unresolved `[0,1]` support to the old forecast. Final-cutoff knowledge
of an empty session cannot leak backward into a historical prediction.

Late, rejected, missing and censored observations retain a `[0,1]` completion
interval. Any unresolved historical rate prevents a point forecast. At least
five history sessions are required, and all warmup/abstention candidates remain
visible. These intervals express missing-data identification support; they are
not Bayesian credible intervals or frequentist coverage guarantees. The output
is a reconstruction of what was knowable, not a claim that these forecasts
were logged prospectively during the session.

For the same observed candidate, realized forecast improvement is:

`(frozen baseline probability − observed target)² − (new probability − observed target)²`.

Positive values improve Brier loss; negative values remain negative. The report
includes the observed-subset mean, forecast coverage, and a conservative
equal-session full-roster improvement interval. Unscored candidates contribute
`[-1,1]`, so selective abstention cannot manufacture a full-roster improvement.
This is realized forecast-quality feedback. It does not establish the causal
return on a research intervention, P&L improvement, or compute-dollar ROI.

### Counterfactual comparison

The report reuses the existing verified no-chase diagnostic. It removes an
actually observed chase after an independently observed zero-fill initial
order, keeps the same parent quantity and horizon, and conserves its direct
shortfall difference. It remains a path-conditional comparison. It creates no
alternative fills, no independent rewards for a policy evaluator, and no
claim of intervention-based causal policy value.

### Fixed-beta benchmark adjustment

The economic endpoint comes only from independently signed round trips with
matched entry fees/rebates, exact cash reconciliation, complete inventory and
full session coverage. It uses opening cash as the capital denominator.
The benchmark uses fresh receipt-causal marks at regular-session opening and
closing. The coefficient is frozen in the plan; there is no fitting against
these returns.

The reported adjustment is clipped session cash return minus the frozen beta
times clipped benchmark return. Raw benchmark return is retained, and values
outside the support trigger a blocker. Missing benchmark marks widen the
interval by the full support times `abs(beta)`. This is a defined benchmark
adjustment, not estimated factor alpha or evidence of live trading skill.

The cash-return interval is retained even when benchmark marks are missing:
`[cash_low − abs(beta) × support, cash_high + abs(beta) × support]`.
A zero coefficient requires no benchmark information to calculate this
adjustment. Missing benchmark data cannot erase already verified cash evidence.

### Conserved multidimensional entry-horizon attribution

For the original target quantity `Q`, actual filled quantity `q`, decision
midpoint `D`, horizon midpoint `H`, actual entry notional `N`, and net fees `F`:

`marked P&L = qH − N − F`

`= Q(H − D) − timing cost − within-leg execution cost − F − unfilled opportunity cost`.

The existing verified cost decomposition supplies the components. The new
report checks an exactly zero Decimal conservation residual, preserves
negative costs/price improvement, and retains the original parent quantity
when a chase used fewer shares. It never adds opportunity cost twice.

Each attribution row reports `horizon_ts_utc`, copied from the verified cost
route. This is the existing cost policy's valuation target. The separate
diagnostic plan's `horizon_seconds` governs the opportunity-decay curve and may
differ; changing that plan never moves an attribution valuation or its cash
components to a different target.

The identity is entry-horizon marked P&L. It is separate from realized exit
P&L. Other costs are null rather than inferred zero: financing, taxes or impact
outside the signed fee definition cannot be manufactured by an attribution
formula. The signed round-trip report remains the authority for realized
paper cash economics.

## Evidence acquisition planning

[`paper-evidence-acquisition-plan`](PAPER_EVIDENCE_ACQUISITION.md) rebuilds these
same originals and turns the remaining uncertainty into an ordered repair list.
It explains which missing session, quote, fee/cash reconciliation or label
prevents each conclusion, and bounds how much complete resolution could shrink
the current identification interval. Its ranking does not infer future alpha,
research spending returns, or permission to promote a model.

## Statistical and operational boundaries

These diagnostics introduce no significance test, multiple-testing exception,
promotion score, order authority or live credentials. They reuse the cohort's
existing preregistration, calendar and completeness controls and do not replace
its sequential inference or independently reserved paired-study procedures.
The underlying paper venue is a simulator; synthetic test fixtures establish
software behavior, not execution quality or profitability.

References informing the implementation:

- [Gneiting and Raftery, Strictly Proper Scoring Rules, Prediction, and Estimation](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf):
  proper scoring for probability forecasts. This implementation uses the
  binary Brier loss directly and makes no dependence-based confidence claim.
- [scikit-learn TimeSeriesSplit documentation](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html):
  chronological evaluation and gaps. Scorpion additionally gates actual label
  availability and excludes overlapping session evidence; it does not depend
  on scikit-learn or random cross-validation for these diagnostics.
