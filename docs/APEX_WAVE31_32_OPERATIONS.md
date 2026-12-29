# APEX XXXI–XXXII protected futures paper gate and repair research

## Scope and trust boundary

New campaign IDs **must start with `guarded-`** to use the protected flow.
That prefix is included in the existing signed campaign digest. The legacy
journal initializer rejects such IDs without an independently signed gate
enrollment. All legacy append/reservation APIs deny new entries to protected
journals without a valid dual-signed admission. Existing unprotected campaigns
retain historical compatibility; migrate by creating a new signed campaign,
not editing the identifier or migrating a live position. This is not a global
broker gateway or a way to prove completeness of an external account.

Paper shadow reservation is still not permission to send a real or simulated
broker order. No external broker transport, live order, automatic promotion,
or quarantine release is implemented. The safety boundary assumes trusted
operator code, externally pinned signing keys/clock, independently retained
journal checkpoint and archive head, and a private local filesystem. A privileged
operator with colluding signing keys can attest false evidence; signatures do
not independently prove the declared provider connection or source truth.

## Protected enrollment and reservation

Run `python -m scorpion.apex_wave31_cli MODE --input PATH --input-sha256 HASH
--trust PATH --trust-sha256 HASH --archive PATH --journal PATH --out NEW_PATH`.
The input trust registry and action input must be hash pinned.

1. Initialize Wave XXX archive with a presealed roster of protected campaign
   hashes. The next campaign must be at exactly the expected ordinal, with
   matching venue/account, and the previous archive head must be retained by
   an independent operator. Seal enrollment with the same custodian:
   `apex-entry-gate-enrollment`, digest of Enrollment containing the campaign
   hash, account policy hash, archive binding and head, memory report digest,
   independent market key, mark age/gap and drawdown limits. The enrollment
   cannot expand the account policy drawdown limit.
2. `init` (RESEARCH_ONLY) verifies the archive under BEGIN IMMEDIATE and creates
   the protected journal before campaign start. Header binds the signed
   enrollment; a legacy header cannot be read for a protected campaign.
3. `review` (RESEARCH_ONLY) recomputes the entire existing Wave XXIX dossier,
   joins actual journal audit and retained archive, and recomputes marked
   equity from signed provider and independent quote-mark series covering
   campaign start through the latest journal event. Gate failures return
   blockers, never a ticket. The mark claims bind
   (enrollment digest, audit digest, memory digest) and the complete mark rows.
4. Account reviewer signs ticket using `apex-entry-gate-review`; paper observer
   signs (ticket, reviewer claim) using `apex-entry-gate-observer`. Both must
   precede the reservation event. Event, audit, exposure, risk stress, archive
   head and expiry are bound. Existing economic and recovery claims are
   separately required. `reserve-shadow` uses SUPERVISED_PAPER_SHADOW_ONLY.
5. Official command acquires archive write reservation first, rereads and
   recomputes every gate, then holds that lock through the protected journal
   compare-and-swap. Journal proof and event insert commit together; expiry
   checks run before commit. The proof changes the event-chain head, and audit
   replay checks every historical protected admission. An exact entry retry
   fails closed. Exits, cancels and acknowledgement/fill reconciliation remain
   available even if entry is disabled. Persist independent checkpoints.

The low-level Python function checks signed tickets and journal scope; it does
not acquire the archive lock itself. Only the Wave XXXI command recomputes the
full admission against the locked archive. Do not expose low-level signing or
journal functions as public order APIs. The archive head is fixed at enrollment
and cannot rotate during the campaign. Archive migration without risk reset or
multiple independently sealed rosters for the same account is still an
operator governance problem.

Online drawdown is sampled, not continuous. Mark gaps, unobserved executions,
ambiguous orders, absent quotes, reconciliation differences and stale latest
marks block entry. Conservative liquidation marks include stress and fees.
Current marks inherit historical closed equity and drawdown; previous
campaign intraday high-water marks are not yet archived as continuous equity.
All actual entry assessment still requires a flat account under Wave XXIX.

## Wave XXXII research modes

`python -m scorpion.apex_wave32_cli MODE --input PATH --input-sha256 HASH
--trust PATH --trust-sha256 HASH --out NEW_PATH [--archive PATH] [--journal PATH]`.
All modes require RESEARCH_ONLY. No raw serialized downstream report is accepted
in the CLI instead of recomputing the underlying evidence.

- **attribute:** reconstruct Wave XXV from actual journal, provider snapshot and
  native capture; ensure the journal did not change during reconstruction.
  Compare each actual fill with a strictly earlier independent BBO benchmark.
  All cash identities use twice-cents (integer midpoint arithmetic):
  realized = midpoint − spread − fill shortfall − actual fees. For comparable
  full-quantity modeled paths, the paper/model gap also decomposes into
  midpoint timing gap and modeled friction. Missing benchmarks remain unknown.
  This is accounting, not proof a different execution would have filled.
- **trial:** a complete chronological archive of 6–16 pairs of campaigns,
  precommitted neutral campaign slots, one baseline and one candidate strategy,
  independently signed seed reveal and allocation, no retrospective exclusion
  or treatment crossover. Exact sign randomization enumerates 2^pairs clipped
  campaign contrasts under the sharp no-effect null; raw effect and per-pair
  downside gates remain mandatory. Zero-trade campaigns remain in the trial.
  Seed entropy, lack of interference, actual deployment adherence and external
  provider truth must be independently established. Trials are preplanned,
  not automatically commissioned mid-roster by a learning agent.
- **forward:** sealed 3–32 later native captures, fixed baseline/challenger
  delays and horizons, identical market/friction model, matched complete intent
  roster, no reused signal/export identity, no optimistic-cost substitution.
  Reports matched net and adverse sampled liquidation differences, rejecting
  unknown paths rather than dropping them. This is an offline shadow replay
  of timing/horizon hypotheses, not an alternative executed strategy.
- **surveillance:** verify complete archived campaign roster, compute conditional
  adverse-rate mixture e-process with family-wise strategy alert thresholds,
  preserve peak evidence, and separately compute an explicitly model-dependent
  Bayesian adverse-campaign posterior. Includes zero-fill campaigns. Shared
  instrument, regime and direction loss cohorts are diagnostic overlap, not
  correlation or proof of a common causal factor.
- **rehabilitate:** recompute trial, prospective replay and surveillance; require
  disjoint signals and distinct chronological campaigns, same proposal binding,
  independent signatures, no adverse findings, minimum observed episodes.
  Only emits rejection or further research review. It never restores capital
  permission, mutates a strategy, or unquarantines an old strategy.

A proposal digest is a declared research identity, not proof of training-data
independence. The operator must retain actual proposal and training lineage,
commission fresh forward and trial evidence, prevent repeated holdout reuse,
and approve any new protected account roster separately. Authenticated provider
paper campaign remains a prerequisite for a production readiness claim.

## Verification

Run the repository Ruff, mypy, pytest and full existing CI. Local APEX regression:
`PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q`.
Tests are synthetic engineering evidence, not return forecasts.
