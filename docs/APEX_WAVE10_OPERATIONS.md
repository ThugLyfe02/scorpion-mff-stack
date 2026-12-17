# APEX Wave X — observed evidence, robustness and lifecycle review

Wave IX exact-head CI #722 passed. Wave X is research and paper evidence
review only. No provider selection, live broker integration, order routing,
submissions, cancellation transmission, strategy promotion or actual
financial returns are represented. All amounts use integer cents unless
specified. Provider signatures are role-pinned reviewer attestations, not
vendor-issued proofs or evidence of successful authentication.

## Seven executable, private review modes

Use `python -m scorpion.apex_wave10_cli MODE --input ... --input-sha256 ...
--trust ... --trust-sha256 ... --out ...`. Input must declare authority
RESEARCH_ONLY. The trust registry is independently hash-pinned. Output is
exclusive-create mode 0600; no overwrite. Only snapshot and gap accept
`--journal`. Signatures are Ed25519 and reuse existing scope separation.
Inspect the exact dataclass definitions before signing; timestamps are
attested claims rather than trusted external timestamping.

### 1. Provider snapshot reconciliation
`snapshot` reconstructs the current SQLite shadow journal with the Wave IX
audit command. The normalized snapshot contains the full account's position
roster, working venue-order identities, remaining quantities, and historical
fills since the campaign starts. Compare immutable economic fill fields;
observer receipt timestamps can differ. Explicitly fail on unacknowledged
working orders, stale observations, missing current checkpoint, incomplete
history, freeze, orphan orders, mismatched positions and fills. The source
protocol is read-only; a caller-supplied adapter can read once with no
automatic retry. It has no authenticated implementation yet. It does not
prove venue completeness, identity, or that the account opened flat.

Inputs: journal_audit, snapshot, claim, audit_claim, now_ms, max_age_ms.
The reviewer signs the actual audit digest (apex-provider-audit-review);
the observer signs the snapshot (apex-provider-snapshot).

### 2. Execution and markout diagnostics
`markout` compares each signed paper fill against the displayed executable
side immediately before the reported execution time, computes entry-reference
cost, full spread, fees and side-aware liquidation markouts at each fixed
horizon. Stale or missing quotes remain unknown; no complete total if one
cell is missing. A negative horizon markout is adverse on that fill, not
proof of informed flow, impact, or execution toxicity. Quote marks must
be available strictly prior to their mark time; no future quote is used
as the arrival benchmark. Horizon values are retrospective diagnostics.

Inputs: campaign, fills, books, policy, fill_claim, quote_claim. Both signatures
bind the hash of (campaign, policy) and their corresponding complete roster
(domains apex-markout-fills and apex-markout-books).

### 3. Regime and path survival
`regimes` reruns the signed native capture and fixed policies. Each scenario
is a permutation of every predeclared session, with a supported stress tick
cell and nonnegative extra friction charged at entry. Entire within-session
marked paths are retained. Each candidate sees the same scenario roster,
including the original order and no-extra-cost baseline. Do not stop at a
simulated target; later breach still counts. Unknown paths remain unknown.
Results show conditional scenario survival counts, not probability of payout,
expected ROI, or a statistically valid resampling estimate. Work is bounded.
No candidate is chosen. Never select the scenario roster after viewing results.

Inputs: plan, segments, records, capture_claim, native_policy, policies, size,
regime, seal, review. The seal binds plan hash, execution-policy hash, regime
policy. The researcher signs that pin together with runner report hash.

### 4. Historical lineage
`lineage` regenerates dated acquisition requests and signed native admission.
Links each MBP-1 request and downloaded artifact digest to its separately
normalized export and converter digest, exactly matching symbol, instrument
and request window. Missing mappings, declared gaps, capped record count and
native admission blockers cannot qualify. MBO/trades are not interpreted
as MBP-1. This is reviewer-attested lineage, not byte verification or a DBN
decoder. Independently rehash raw and converted files and check vendor metadata,
billing, and transformation correctness before admitting real evidence.

Inputs: plan, segments, records, capture_claim, bindings, acquisition_policy,
approval, download, conversions, receipt_claim, lineage_claim. Receipt hash
binds acquisition digest, approval and download report; conversion hash binds
download, native report and conversions. No acquisition request is issued.

### 5. Marginal portfolio attribution
`marginal` reconstructs the existing signed portfolio guard then computes
standalone scenario loss, contributions at the original worst joint shocks,
and exact worst-loss reduction under removal of each position or working
order. The worst shock can switch after removal. No cross-account credit;
marginal contributions need not sum to total stress. No liquidation or order
suggestion. Inputs: limits, states, actual, proposed, contracts, shocks, policy,
rule_claim, state_claim, proposal_claim, now_ms, claim, guard_claim. Both
additional claims bind guard digest and reconstructed risk inputs.

### 6. Strategy degradation and monotone retirement
`retirement` reconstructs the existing presigned forward surveillance roster
and session evidence. No alert may be deferred; independent ACCOUNT_REVIEWER
can record quarantine or retirement. A previously recorded state cannot be
downgraded when its externally retained digest is supplied. The input prior
is not a self-authenticating history or rollback protection; operators must
retain the canonical head separately and refuse forks. The command does not
automatically suspend a venue or alter strategy eligibility.
Inputs: roster, policy, seal, sessions, observer_key, now_ms, review, prior,
monitoring_claim, decision_claim. Reviewer signs decision incl. previous digest.

### 7. Model-to-paper execution gap
`gap` reconstructs the integrated paper lifecycle and independently marked
evidence from the local journal, plus the native modeled path. Requires one
intent per signal, matching direction, dated contract, quantity, fixed arm,
delay and stress. Incomplete paper or modeled cells preclude a total.
Difference includes all modeling/execution discrepancies and is not a causal
estimate of slippage, nor proof of live returns. Inputs: journal_reconcile,
plan, segments, records, capture_claim, native_policy, policies, size, arm,
delay, stress_ticks, model_claim, paper_claim. Sign campaign/model/arm scope
and independently sign scope plus integrated paper report.

## Remaining real-world admission gates

* Choose a futures provider with an independently authorized paper account,
  read-only API and explicit account identifier; never commit credentials.
  Implement and test its specific schema, authentication, clock semantics,
  pagination, account isolation, and complete-history guarantees.
* Obtain the dated historical request roster, reviewed cost estimates,
  explicit variable-billing approval, verified entitlements, and actual raw
  files. Acquisition and conversion are not executed by Wave X.
* Run a supervised paper campaign with independent observers, complete
  raw exports, retained signed checkpoints and externally verified rules.
  No live route is enabled. Continuous risk is not established by sampling.

### Local byte-verification extension
Optionally pass `--artifacts PRIVATE_ROOT` in lineage mode. Read the exact
acquisition/request directories created by the download path, with private
permissions, no symlink traversal in the generated directory levels and
exclusive fixed filenames: capture.dbn.zst, normalized.csv and converter.py.
Stream-hash every raw receipt against its declared size and digest; hash
the converter artifact without executing it, independently reparse every
normalized CSV, and compare the exact segment and NativeRecord roster.
Reject changes during reads, incomplete files and bounded-size overflow.
The actual transformation from DBN bytes to CSV is still not independently
decoded, so passing this does not establish raw DBN-to-CSV correctness.
