# Paper evidence acquisition planner

`paper-evidence-acquisition-plan` answers a practical question: **which missing
evidence is preventing a useful conclusion, and how much of the current
uncertainty could resolving it remove?**

The planner rebuilds the original signed cohort and fixed-plan diagnostics. It
accepts the same source-file arguments as `paper-research-diagnostics`; it has no
input for a caller-authored scorecard or claimed performance report. Every output
is bound to the original diagnostic report, diagnostic plan, cohort and cutoff.
It emits a canonical, content-addressed repair plan with no execution, training
or promotion authority.

## What the planner produces

| Output | Meaning |
| --- | --- |
| Current uncertainty by metric | Equal-session bounds and identification width for every fixed delay, forecast Brier improvement and fixed-beta cash return |
| Ranked evidence actions | Specific missing sessions, raw originals, quote observations, account closeouts, target labels or prospective-history requirements |
| Traceable observation IDs | Exact session, source hash, feature ID, route/delay or fill/markout affected |
| Conditional reduction ceiling | How much current interval width complete resolution could remove, in that metric's own units |
| Historical resolution scope | Whether an original must already exist, a contemporaneous receipt is indispensable, or only a new prospective design can help |

The metric intervals are missing-data identification support. They are not
sampling confidence intervals, profit forecasts or estimates of the value of
buying data. Every action reports zero guaranteed width reduction; the ceiling
conditions on fully resolving all relevant facts with eligible original data.
An unavailable, invalid, late or contradictory original may resolve nothing.

## Ranking and arithmetic

The ordering is deterministic and does not select priorities based on favorable
realized returns:

1. Restore missing or invalid complete session evidence.
2. Recompile original source material where only normalized signed content was checked.
3. Resolve already eligible quote, account-closeout or forecast-target evidence.
4. Improve prospective history or valuation horizons in a new frozen plan.

Within a stage, the planner ranks the largest fraction of any current metric's
width that could be removed, then the number of affected metrics. Date, action
name and observation IDs break ties. Basis points and squared probability loss
are never added into a synthetic financial score. Different actions can share
dependencies, so action ceilings are explicitly non-additive.

For an equal-session metric with `N` elapsed sessions and clipped support
`[-C, C]`, one entirely missing session contributes at most `2C/N` to current
width. If a known session has `M` routes and `K` missing eligible marks, its
route-weighted contribution is `2C × K/(N × M)`. A separately covered empty
session contributes zero. Unknown sessions never become empty sessions.

For example, a synthetic four-session cohort with `C = 1000 bps` and one missing
session has at most `500 bps` of delay-curve width attributable to that session.
This says nothing about whether the missing result is profitable, whether its
originals exist, or whether acquiring evidence is worth its cost. Arithmetic
uses 50-digit Decimal precision; final subtraction can differ by its last
precision unit, and each ceiling is capped at the current reported width.

Account-closeout uncertainty and missing benchmark uncertainty are retained as
separate terms. Resolving verified cash does not require pretending a benchmark
mark was observed. An integrity-only raw-recompilation action reports no invented
numerical benefit.

## Repairing history has hard limits

| Situation | Planner behavior |
| --- | --- |
| Whole session is missing or invalid | Requires original journal, signatures, source artifacts and complete coverage; selected favorable routes are insufficient |
| Quote was never captured contemporaneously | Requires previously retained receipts; a historical download cannot acquire an earlier receipt timestamp |
| Fixed horizon is outside the eligible session | Proposes a new prospective plan and gives no historical reduction credit |
| Historical fill forecast abstained for insufficient prior history | Preserves the abstention; later sessions cannot turn it into a forecast that was knowable then |
| Earlier label arrived after the historical embargo cutoff | Preserves that actual availability time; later knowledge cannot leak into the old prediction |
| Existing point forecast lacks its target outcome | Requests independent order/fill observations; rejected or censored labels are not converted to zero fills |
| Raw CSV rows reproduce but full coverage originals were never pinned | Reports the narrower v2 proof scope and retains the stronger provenance repair |

Missing markouts retain their fill/horizon IDs even though no finite dollar
support has been declared for those rows. The planner therefore proposes an
evidence action without inventing a dollar-valued reduction bound for markouts.

## Command

```sh
python -m scorpion paper-evidence-acquisition-plan \
  --plan /private/diagnostics.json --plan-sha256 PLAN_PIN \
  --cohort /private/cohort.json --inputs /private/session-inputs.json \
  --trust /private/trust.json --cost-policy /private/cost-policy.json \
  --economic-inputs /private/economic-inputs.json \
  --raw-inputs /private/raw-inputs.json --raw-inputs-sha256 RAW_INDEX_PIN \
  --as-of 2026-12-12T02:00:00+00:00
```

Omit the economic or raw index when those originals do not exist. Their absence
remains visible in the resulting plan. A successfully constructed plan returns
zero even when it lists work; invalid input or failed verification returns one.
The command performs no provider request, file mutation, training, scheduling,
execution-policy edit, model promotion or order submission.

The planner is an operational extension of the
[fixed-plan research diagnostics](PAPER_RESEARCH_DIAGNOSTICS.md). Existing
statistical qualification, reserved studies, independent review and operator
authority remain separate. Synthetic regression fixtures prove the arithmetic,
provenance checks and temporal restrictions; genuine campaign observations are
still needed to learn anything about trading performance.
