# APEX VIII — acquisition and native research qualification

Research and human review only; no broker login, trading, promotion, order
submission or live activation. Wave VII exact-head CI #716 succeeded.

## Historical acquisition
Databento SDK is optional, deliberately imported only by the explicit download
command. The Wave V acquisition planner regenerates exact dated instrument
requests from plan, bindings and policy. Independent MARKET_DATA_REVIEWER
signs (acquisition.report_sha256, estimates), domain apex-download-estimates.
CUSTODIAN signs PurchaseApproval, domain apex-download-approval. Both claims
must bind a complete, fresh, under-budget manifest. Approval must explicitly
acknowledge variable billing. The estimate count plus one is the SDK record
limit; a limit is not proof of coverage. Reconcile provider sender bytes and
charges independently. Do not use a paid API without operator consent.

The private operator-owned work directory must already exist with mode 0700.
A durable exclusive acquisition hash directory and per-request attempt record
are fsynced before calling the SDK. No automatic request retry by Scorpion;
SDK internals may retry. An exception, crash or incomplete report requires
billing and artifact reconciliation. Never delete the attempt directory
to retry; preserve independent backups and coordinate one operator/directory
across machines. A copied or rolled-back directory can defeat local duplicate
suppression. The byte cap is enforced after download, not as a provider-side
hard storage/billing limit. Raw artifacts are unreviewed; retain them, decode
through a reviewed SDK, verify count, definitions and complete coverage,
then normalize and independently admit using Wave VI.

SDK documentation:
https://databento.com/docs/api-historical/timeseries/timeseries-get-range?lang=python
Store a rotated DATABENTO_API_KEY in private secret storage. No credential
in commits, CLI arguments or logs. Actual API, entitlement and SDK integration
not exercised in this environment; test uses fake provider only.

## Native sealed research
A custodian pins plan/capture/session digests for separate train and holdout,
complete admitted roster, embargo, and frozen configuration. Whole paths and
capture windows must fit the split. Train selects deterministic maximin
clipped paired contrast across friction cells, requiring complete matched
roster, session count, positive modeled net and no account breach.
Researcher signs training digest; custodian signs exact release. Holdout
replays only frozen selected and baseline policies. No holdout reselection.
This is descriptive qualification, not a p-value, alpha proof or permission
to trade. Signatures are not proof of actual secrecy or trusted timestamps.
The custodian must independently reproduce training and validate the source
roster before releasing holdout. All evidence stays private. The account
evaluator now supports whole-roster monitoring after target attainment
for research; the original stop-at-target default remains for scenario tests.

## Multi-account portfolio dossier
ACCOUNT_REVIEWER signs (limits, contracts, shocks, policy), domain
apex-portfolio-rules. PAPER_OBSERVER signs (states, actual), domain
apex-portfolio-state. RESEARCHER signs (rule hash, state hash, proposed),
domain apex-portfolio-proposal. Three distinct pinned keys required.
Check rules validity, dated contract lifecycle, snapshot freshness/skew,
reconciliation, count parity and global/individual exposure and buffers.
Working and proposed exposures are treated as potentially filled.
Stress uses joint NQ/ES positive/negative quadrants, no offset credit between
legs/accounts, and sums standalone account maxima. Gross standard exposure
counts as ten micros. Live account state is explicitly unverified and blocked.
No actual drawdown bound, execution guarantee, verified provider rules or
proof of account authenticity. Independently acquire provider terms, pin
the document digest and interpret the current account's exact rules before
signing; no generic funded-account preset is claimed to be accurate.

## CLI
python -m scorpion.apex_wave8_cli MODE --input evidence.json
--input-sha256 SHA --trust trust.json --trust-sha256 SHA --out new-report.json

All inputs have authority RESEARCH_ONLY. Fresh output file mode 0600.
* download: plan, bindings, policy, estimates, approval, quote_claim,
  approval_claim. Requires --authorize-historical-download PRIVATE_DIRECTORY.
* train: seal, seal_claim, roster, plan, segments, records, capture_claim,
  sessions, config.
* release: same holdout-only input plus training, selection_claim,
  release, release_claim. Do not provide training data in holdout command.
* portfolio: limits, states, actual, proposed, contracts, shocks, policy,
  rule_claim, state_claim, proposal_claim, now_ms. Explicit trusted wall clock
  supplied by operator; don't reuse old snapshots.

## Trading-floor gate
1. Authenticate actual historical data and complete signed source roster.
2. Freeze experiment family and independently evaluate untouched holdout.
3. Obtain a supported futures paper venue with explicit paper environment,
   account credentials, trading permissions and supervised operator.
4. Obtain venue-native orders/fills and independent reconciliation; test
   stale data, duplicate orders, disconnects, restart, limits and flattening.
5. Separately approve exact account, quantity, daily loss, drawdown,
   session/calendar, kill switch and human authorization before any live
   implementation. Do not self-promote from these research artifacts.

Regression command: PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q

## Research attribution and capacity
The factorial command computes 2×2 matched exit-policy/latency contrasts,
including their interaction and the combined difference. Missing any arm
blocks a complete-case contrast; full-roster clipped intervals retain unknowns.
This is descriptive counterfactual replay and not causal identification.
The lag command evaluates a fixed signed NQ/ES lag grid with pre-grid receipt
availability, bounded return quantization, matched pair counts, signed R²
and sign agreement. Positive lag means NQ earlier than ES in the diagnostic.
No lead-lag winner selection or evidence of causality; use independently
sealed samples and multiplicity control before further research.
Capacity-frontier scales predeclared subscriber cohorts against the same
native visible quote scenario, retaining unknown allocation bounds. First
threshold crossing only if even optimistic unknown allocation cannot meet
declared minimum. No market-impact or real subscriber capacity estimate.
The three modes share plan, segments, records, capture_claim, native_policy.
Factorial adds policies, size, factorial_policy. Lag adds lag_policy,
nq_symbol, es_symbol. Capacity-frontier adds cohorts, capacity_policy,
scales, minimum_allocation_bps. All reconstruct signed capture admission.

## Native readiness dossier
The readiness mode joins the native Holdout, existing PaperQualification,
and recent GuardReport. Independent reviewers sign the final artifacts
and the risk reviewer binds all three plus the readiness policy. Domains:
apex-native-holdout-review (CUSTODIAN, holdout digest), apex-native-paper-review
(PAPER_OBSERVER, paper digest), apex-native-risk-review (ACCOUNT_REVIEWER,
stable hash of holdout digest, paper digest, risk digest, policy digest).
Require fresh portfolio review, positive complete holdout and paper nets,
minimum matched sessions/round trips, bounded closed paper drawdown and
risk status. The output is independent-human-review eligibility only.
Existing broker paper evidence does not establish intraday paper drawdown
or a real account connection; these remain hard external blockers.
CLI readiness: holdout, paper, risk, policy, holdout_claim, paper_claim,
risk_claim, now_ms. The reviewers must reproduce underlying artifacts.
