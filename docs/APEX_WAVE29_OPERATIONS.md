# APEX XXIX — post-loss recovery discipline and loss autopsy

Purpose: preserve the ability to investigate and evaluate new supervised
paper opportunities after losses without turning a desire to recover into
a risk-sizing signal. No profit-recovery deadline, martingale, increased
risk target, live order routing or guaranteed loss recovery.

## Decision-time accounting

Use the current signed checkpoint, actual shadow journal audit and matched
complete declared PAPER account snapshot required by Wave XIX. Recompute
Wave XXVIII's economic witness and existing entry review. Pin the same
joint directional shock roster and friction policy used by the underlying
risk guard. Compare the same audit/snapshot and exact intent, not a separately
supplied P&L figure. Refuse new entries when any open exposure, working
order, ambiguous history, stale evidence or reconciliation problem remains.
If reconciliation is blocked, no episode results are established; the empty
known roster and zero known totals are not a claim of zero actual losses.

Reconstruct fee-inclusive flat-to-flat episodes from signed fills, including
multiple episodes of the same intent. Aggregate by observed close clock;
at tied clocks process losses before gains for a conservative grouped
closed-equity drawdown, and do not reset a losing streak on a tied win.
Track gross losses without gain offsets, peak-to-trough grouped closed
drawdown, maximum loss streak, and descriptive time underwater/recovered.
A recoverable-duration metric is never a deadline or sizing input. It is
not intraday equity drawdown; partial open losses and continuous market
marks need distinct independent evidence.

## Monotone restrictions

Custodian signs the exact campaign and policy before campaign start:
base micro-equivalent and stress ceilings, gross-loss/drawdown/single-loss
hard barriers, maximum historical loss streak, loss-count reduction
schedule (10000 bps initially, strictly lower after first loss, never
increasing, ending in zero), cooldown, freshness, fixed joint shocks and
incident reviewer key.

After a loss, scale the smaller of baseline and the smallest previous
losing episode's peak micro-equivalent exposure and modeled joint stress.
The stress ceiling is further limited by remaining cumulative gross-loss
and maximum-grouped-drawdown budgets. Wins never replenish the ceiling;
once a hard barrier is reached, entry remains blocked for the campaign.
No quantity is derived from the dollar amount needed to break even.
Modeled shocks are not guaranteed loss bounds or actual margin limits.

Require a newly observed, different source signal after the latest closed
loss, a completed cooldown, current Wave XXVIII witness/entry review, and a
fresh separate RESEARCHER incident claim over exact policy and loss roster.
The incident contains an evidence digest and a disposition; a signature
only establishes the declared review, not root-cause truth. Unknown/control
failure blocks; a later loss invalidates an earlier incident roster. The
incident reviewer must differ from entry and economic review producers
as enforced in the CLI. This is not an autonomous recovery approval.

## Retrospective autopsy

After a campaign, recompute Wave XXV full-roster outcome accountability
against the journal and capture. Queue losses by descriptive joint findings:
modeled downside, negative paper/model gap, missing replay, partial quantity
or reservation chronology. Affected gross loss is a triage proxy, not dollars
recoverable by fixing that task; a loss may feature in multiple findings.
Missing outcomes stay unresolved. No causal attribution, profit estimate,
or automatic incident clearance follows from the queue.

## Optional stronger shadow path

Require a fourth signed account-reviewer claim binding recovery report,
witness, dossier, verdict and exact reservation event. Reuse current Wave
XXVIII economic approval, Wave XXIV review approval, event approval and
atomic journal CAS. Enforce the shortest expiry before the transaction and
before commit. Existing legacy paths are unchanged: this is an opt-in
strengthened paper path, not a global change of account enforcement.
Policy and losses are scoped to a single sealed campaign; replacing the
campaign could otherwise reset this budget, so a separate durable cross-
campaign account risk control is required before any broader deployment.

## Commands

```bash
PYTHONPATH=src python -m scorpion.apex_wave29_cli autopsy \
  --input autopsy.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --journal shadow.sqlite --out autopsy-report.json

PYTHONPATH=src python -m scorpion.apex_wave29_cli review \
  --input review.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --journal shadow.sqlite --out recovery-report.json

PYTHONPATH=src python -m scorpion.apex_wave29_cli reserve-shadow \
  --input reservation.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --journal shadow.sqlite --out recovery-receipt.json
```

Autopsy: authority RESEARCH_ONLY, outcome_review (Wave XXV input),
gap_review_threshold_cents. Review: authority RESEARCH_ONLY,
economic_review (Wave XXVIII review input), policy, seal, incident and
incident_claim (null together before loss). Reservation:
SUPERVISED_PAPER_SHADOW_ONLY, review (without authority), review_ms,
recovery_claim, economic_claim, review_claim, event, event_claim.
Output private/exclusive and fsynced. No brokerage adapter or order submission.
