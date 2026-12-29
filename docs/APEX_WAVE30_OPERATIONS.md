# APEX Wave XXX — Persistent loss memory and bounded repair learning

**Authority: research and supervised paper review only.** Loss is an observation,
not automatically a strategy defect, and never a reason to increase risk or
set a recovery deadline. No broker calls, live trades, self-promotion, or
automatic release of quarantine are implemented.

## Account memory protocol

`python -m scorpion.apex_wave30_cli MODE --archive PATH --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --out NEW_PATH [--journal JOURNAL]`

All commands require input authority `RESEARCH_ONLY`, an independently pinned
trust file, and a custodian-signed account policy. The policy binds account,
venue, an ordered immutable roster of 2–32 presealed campaign hashes, distinct
account reviewer, provider observer and context observer, gross loss and
closed-equity drawdown ceilings, strategy quarantine count, snapshot age limit,
and account-wide base stress, micro ceiling and nonincreasing loss schedule
ending at zero. Every non-init invocation requires the independently retained
expected archive head. Do not obtain that anchor from the same database.

1. `init` exclusively creates the SQLite archive. Externally retain the genesis.
2. `prepare` rereads the actual Wave IX journal and checkpoint, requires a complete
   reconciled declared snapshot at/after campaign expiry, flat positions, no
   working orders, and no frozen journal. The output binds the report, source
   signals, flat-to-flat episodes (including fees), and signed predecision regime
   labels. Absent labels are UNKNOWN. Context claims are evidence declarations,
   not a reconstructed market-regime classifier.
3. Account reviewer signs the record digest using
   `apex-loss-memory-record-account`; paper observer signs the digest of
   (record, account claim) using `apex-loss-memory-record-observer`.
   `append` recomputes the record, checks both claims and a compare-and-swap
   predecessor under a transaction. Independently store the returned head.
4. `memory` verifies every entry against the roster and retained head.
5. `guard` reconstructs the Wave XXIX review from its actual journal and
   attested economic dossier. It combines prior and current closed losses,
   loss-first grouped drawdown, exact strategy-version loss counts and
   monotone account risk ceilings. A win does not restore consumed gross-loss
   budget; repeated signal/fill identifiers are rejected across campaigns.

The guard is an additional read-only veto diagnostic, not yet an obligatory
atomic dependency of the shadow reservation transaction. Existing Wave XXIX
and earlier commands are unchanged. Do not treat a no-blocker result as a
reservation, deployment approval or account-wide loss guarantee. A sealed
roster does not establish external account completeness, prevent a different
roster being sealed, or provide intraday marked-to-market exposure accounting.
Roster exhaustion fails closed; migration to a new roster must preserve
independently reviewed history. Strategy quarantine is exact-version scoped.

## Constrained recursive learning

Before the first campaign, seal `apex-loss-repair-policy`: account policy
hash, chronological train/holdout split (at least two campaigns each), roster
prefix size, at most 32 candidate veto rules, retained/suppressed sample
floors, minimum observed improvement, maximum suppression coverage.

Candidates specify exact strategy, instrument root, direction, signed market
regime, number of prior observed losses and a bounded lookback. The replay
only counts closes strictly before each decision and resets its lookback
at campaign boundaries. All archived baseline outcomes remain available
as shadow observations. `learn` selects exclusively on training, evaluates
only the selected rule on the holdout, and rejects inadequate samples,
excessive suppression, adverse per-campaign deltas, or unknown loss context.
A suppressed winner is recorded explicitly; the baseline is not rewritten.

`review-repair` recomputes the proposal and requires an independent researcher
signature after the archive head. The researcher can reject or retain for
further research only. There is no execution or strategy mutation pathway.

This is selective omission replay, not causal attribution, a new execution
simulation, or evidence of future profits. The holdout must not be reused to
tune candidates; operational enforcement of fresh external holdouts, nested
selection, uncertainty estimates, new forward shadow evidence, and governed
promotion remain follow-up work. Tests are synthetic, not trading validation.

## Verification

`PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q`
