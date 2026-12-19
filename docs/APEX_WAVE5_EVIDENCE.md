# APEX Wave V: evidence admission, bounded acquisition, sealed cohorts, paper review

Offline research only. No external venue, live account, purchase, market-data
download, order submission, strategy publication or promotion is authorized.
The components are isolated from the money path.

## Origin: source inventory versus admitted roster

The private archive CSV importer accepts the explicitly named 13-column call
history schema, verifies each raw file SHA-256, bounds bytes/rows, preserves row
ordinal and hash, and emits no raw message text. It accepts only QQQ/SPY as
futures-transfer candidates. Correlation hints group ticker, normalized side,
archive date/time, strike and expiry across channels. These are not unique
message identities and not proof of duplicates. No automated deduplication
takes place.

The Eastern display timestamp parser checks roundtrips through
America/New_York; missing clocks, ambiguous fall-back times, nonexistent
spring-forward times and invalid formats remain explicit. It produces a
minute/second bucket, never a known original receipt timestamp.

Every candidate must be signed off in a complete INCLUDE / DUPLICATE / EXCLUDE
roster by a configured source-review key. INCLUDE requires original unique
message ID, directional side, an event within its archive display bucket,
and separately supplied receipt time at or after event; duplicate references
must identify an included canonical row and the same message, ticker and side.
An excluded candidate cannot masquerade as an admitted signal. Reviewable
evidence hashes and reason IDs are required. A valid signature provides key
control and integrity, not independent proof the original message exists or
that the reviewer accurately observed its receipt. Unauthenticated archive
source timestamps are never converted into trading receipt timestamps.

### Actual private-source exercise

The inventory CLI was exercised using the six primary archived call-history
CSVs (not overlapping backup/history files). It counted 10,780 source rows,
9,084 out-of-scope rows, 1,696 QQQ/SPY candidates (1,350 QQQ, 346 SPY), 68
correlation groups covering 142 rows, 1,695 parseable display-clock buckets,
one missing display clock, and two unidentified directional labels. The
inventory does not assert 1,696 unique trades or authenticated receipts.
No private message text, raw dataset, account credentials or source archive
was added to Git. No genuine source reviewer signature was available, so no
real rows were admitted for trade replay. This is source coverage, not alpha.

## Acquisition: cost-estimation manifests

Provide dated contract windows and separately verified GLBX.MDP3 definition
bindings with instrument IDs. No guessing provider symbol strings or rolling
through continuous charts. The planner covers the original source clock,
receipt, configured lookback, maximum delay, entry-relative horizon, possible
exit wait and quote gap. For each signal it requires the matched mini/micro
dated contract pair covering the full interval. Optional peer_context
requires all four dated NQ/MNQ/ES/MES bindings of the same maturity. Missing
definitions, roll crossings or excessive windows remain explicit gaps.

Each request carries dataset, schema (mbp-1, mbo or trades), instrument ID,
exclusive end time, start, source signal IDs and stable request identity.
Overlapping windows can merge within pinned gap/duration limits; when a merge
would exceed the limit, separate potentially overlapping windows remain and
their costs are not silently deduplicated. Request count, aggregate estimate
cost/bytes, missing, stale or future-dated estimates are checked. Estimate
cost is integer micro-US-dollar, externally supplied (round up), not an
actual charge or subscription/entitlement check. This module never calls a
provider. Its output can inform a separately authorized metadata-only query
using Databento metadata.get_cost/get_billable_size/get_record_count. It
cannot authorize a download. The existing historical entitlement audit is not
current authenticated access.

## Sealed two-stage strategy lab

Pin independently managed Ed25519 public keys by role. The canonical signed
message binds domain, key ID, claimed issue time and payload hash. Distinct
roles cannot reuse a key ID or public key. Private keys are operator-owned;
tests generate ephemeral synthetic keys only. Install the existing
paper-evidence extra for the cryptography dependency.

A custodian signs a Seal containing configuration hash, admitted-roster
digest, full disjoint train/holdout/purged ID partition, separate plan/tape/
calendar commitments, split and campaign. The full admitted roster is
checked against the partition and each stage's signal fields. The training
stage receives only training plan, tape and windows; all observed clocks
must be strictly on the training side of the split/embargo and every signal
must have full session coverage. Candidate/contract/risk parameters are
identical at release. No future tape is accepted even if newly committed.

Training uses the previous strategy lab's conservative all-stress maximin
and capital checks; only its selection, training report hash and session
IDs leave the stage. Researcher signs the frozen training-receipt digest.
The same custodian subsequently signs release bound to that exact selection
claim and committed holdout. Strict asserted signature chronology, roster,
calendar, data/config hashes and cross-cohort session nonreuse are checked.
Holdout evaluation reports only the selected arm (or BASE diagnostic
fallback) and baseline for each stress cell, including missingness envelope
and modeled concurrent capital states. Although other candidate rows are
internally computed by the frontier replay, they are not emitted by this
interface and cannot influence frozen selection. Unlike exploratory Wave IV
holdout output, there is no hindsight alternative-arm table in this path.

A caller trusted by the custodian can misrepresent the training receipt or
sign an incorrect archive review; the release verifier does not recompute
training on the release machine. Signatures and claimed timestamps do not
prove true chronological issuance, protected holdout secrecy, independent
organizations or raw provider authenticity. External custodian process,
trusted timestamping, access controls, and independently reproducible
manifest/data audits remain essential. Do not reuse a released holdout.
Do not claim real returns from synthetic tests.

## Paper evidence: independently reviewed, signed and normalized journal

An account reviewer signs a PAPER-only account rule snapshot with explicit
venue/account scope, validity window, gross contract-count and closed-loss
limits, and source document hash. A separate signed intent-roster commitment
must precede campaign start, including campaign, account, research seal and
locked strategy evidence digest. A distinct paper observer signs the
normalized provider journal plus fills after its end. This is a locally
verified signed export, not a connection to an external venue. No order
transport or funded-account rules are inferred.

All fill and order identities are checked, every fill belongs to a frozen
intent, sides and execution/receipt clocks are checked, duplicate IDs cannot
inflate returns, same order cannot serve different intents/legs, and a flat
account with no open orders is required at both boundaries. Split entries and
exits are allowed only if the full entry precedes exits. Missing, incomplete
or conflicting intents block review. Exact signed tick cash flows less
per-fill fees reconcile against independently reported broker net.
Entry slippage versus declared reference and receipt delay are descriptive.
Gross entry-first simultaneous exposure, closed P&L and fixed/trailing
closed drawdown are audited. These are not intraday marked equity; unrealized
losses, partial-close accounting during an open trip, queue position,
cross-margin and actual prop firm terms are not certified. Actual
account-specific constraints and venue authentication must be obtained
outside the module.

## Readiness packet

The locked holdout and paper reports must bind the same seal and exact
strategy evidence digest, be internally hash-consistent, and have independent
custodian/observer review signatures with ordered claimed times. Require
all stress cells to clear declared matched sample floor, no unknowns,
positive clipped lower contrast, positive modeled net, and no observed
capital breach. Require independently signed paper reconciliation, minimum
round-trip count, positive reconciled net and closed-drawdown threshold.
A failure is explicitly blocked; even a pass only returns
DESCRIPTIVE_EVIDENCE_READY_FOR_HUMAN_REVIEW. No automatic strategy promotion,
statistical claim, approval to trade or guarantee of profitability exists.

## CLI (private, offline, no writes to provider)

    python -m scorpion.apex_wave5_cli inventory --input manifest.json \
      --input-sha256 <hash> --out inventory.json

Every input JSON object also contains authority=RESEARCH_ONLY. Output is
exclusive-create mode 0600, hash-bound, no overwrite. Inventory manifest
has files with name/path/sha256 relative to manifest directory; the importer
rejects paths outside that directory. Output is the inventory, not raw CSV.
Other mode inputs (each JSON object exact keys, plus authority):

- admit: inventory, decisions, claim
- acquisition: plan, bindings, policy
- budget: acquisition, policy, estimates, now_ms
- train: seal, seal_claim, admission, plan, quotes, windows, frontier_policy,
  candidates, lab_policy
- release: same as train, with HOLDOUT-only plan/quotes/windows, plus
  training, selection_claim, release, release_claim
- paper: journal, intents, fills, observer_claim, rule, rule_claim, intent_claim
- readiness: holdout, paper, policy, holdout_claim, paper_claim

Signed modes admit/train/release/paper/readiness require separately pinned
--trust and --trust-sha256 (JSON object keys with key_id, role, public_hex).
Use dataclass serialized fields as documented in source. Keys are not
selected from the untrusted claim. The CLI never signs for the operator.
It returns an offline report or raises a scope/integrity error. No secrets,
raw inputs or provider credentials belong in Git.

## Verification and next gates

The regression suite exercises real-format CSV, DST, missing and tampered
reviews, duplicate linking, merged windows, incomplete/freshness/budget caps,
peer requirements, anti-leakage train/holdout boundaries, signature order,
partition completeness, fixed holdout underperformance, partial fills, order
identity, gross exposure, account and net reconciliation and readiness
blocking. Historical source digest reproducibly verified in the private CLI
exercise. Synthetic strategy tests are not empirical futures performance.

Next: independent source review using actual message/receipt records,
current entitled data/definition and cost estimates, explicitly approved
narrow capture purchase, actual exchange calendar, sealed and held-out
futures replay, authenticated paper integration under existing Scorpion
operator controls. No real source signer, custodian, reviewer, external
provider connection or authenticated account was provisioned here.

References:
- Databento Historical Metadata:
  https://databento.com/docs/api-historical/metadata?lang=python
- CME Group Equity Index Roll Dates:
  https://www.cmegroup.com/trading/equity-index/rolldates.html
