# APEX XI — independent empirical diagnostics

Wave X exact-head CI #726 passed. Wave XI remains research-only. It does not
acquire historical data nor transmit either paper or live orders. All output
is derived from supplied signed native capture; no real market results are
implied by synthetic tests. None of these modules authorizes promotion.

## Commands
`python -m scorpion.apex_wave11_cli MODE --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --out NEW_PRIVATE_FILE`

All modes reconstruct the plan and native admission from the input's original
segments and normalized records. Required common fields: authority
RESEARCH_ONLY, plan, segments, records, capture_claim, native_policy, size.
Trust keys are independently pinned, distinct identity/key material, and the
output is exclusive-create mode 0600. No network or venue adapter is used.

### atlas — signal-specific acquisition quality
Extra field: quantity. For each directional or non-directional callout and
each fixed receipt delay, find the unique dated contract and full capture
window with conservative lookback and endpoint wait. Surface missing/blocked
segments, counts, maximum quote gap (including start/end boundaries), spread,
minimum two-sided displayed depth, stale count, first strict subsequent
receipt/event wait and endpoint wait. It deliberately diagnoses the whole
window, even after a hypothetical early exit. A stale or thin book is not
necessarily data corruption. This atlas does not establish exchange coverage
or actual queue liquidity.

### integrity — independently check modeled path evidence
Extra field: policies. Reconstruct the native runner and verify the entire
cell roster. For each completed path recompute the first strictly subsequent
entry, fixed endpoint, contiguous observed quote clocks, stale/gap checks,
displayed depth, candidate-only stress price, entry fee, partial exit
quantity, stop/runner trigger progression, delayed fill, liquidation and net
integer cents. Reject rehashed but economically inconsistent output. Unknown
paths are preserved as unknown; their partial prefixes are not certified.
Both the runner and this check rely on the same admitted BBO assumptions,
not independent venue data or actual fill assurance. It cannot detect
adverse excursions between observed quotes.

### repair — cost-conscious data remediation
Extra fields: quantity, repair (max_window_ns, max_requests). Build the atlas,
then group only missing/blocked/empty capture windows by dated contract.
Union intersecting support intervals when within declared limits and retain
all affected signals and reasons. Report unmerged versus proposed
symbol-nanoseconds; this is not actual pricing or savings. Defer unresolved
contract, oversized or capped requests, and separate market/policy problems
such as thin depth or stale quotes from a reason to buy the same data again.
Use existing approved acquisition planner and metadata quote path for any
later purchase. No request is issued, and signal windows can be both proposed
and deferred for different reasons.

### fragility — family sensitivity and missingness tipping point
Extra fields: policies, fragility, seal, review. The family fixes complete
ordered nonoverlapping sessions, exact session-to-stratum assignments, one
baseline, sorted candidate roster, clip cents, cost search ceiling and
minimum coverage basis points. Custodian signs
apex-fragility-seal over (plan hash, execution policy hash, family).
Researcher signs apex-fragility-review over (family hash, runner hash,
integrity hash). Only verified paired paths with matching quantity/contract
and session boundaries enter the known contrast. For each candidate, delay,
and stress, calculate exact rational full-roster clipped lower/upper means,
missing average required to reach zero, worst leave-one-session/stratum
lower bound, and coverage/positivity per stratum. Binary search the maximum
integer additional candidate-only cents per contract with strictly positive
full-roster clipped lower bound. Missing values are assigned the adverse
clip for the lower bound; clipping occurs after incremental cost. A ceiling
hit is not an estimate beyond the cap. These are descriptive sensitivity
checks, not inferential significance, a tradable tolerance or out-of-sample
alpha. Session/stratum definitions and signatures must be fixed externally
before examining outcomes; signed timestamps do not prove secrecy.

### overlap — concurrent model exposure
Extra fields: policies, overlap, seal, review. Seal binds (plan hash,
execution policy hash, overlap policy) under apex-overlap-seal. Researcher
signs apex-overlap-review over (pin, runner hash, integrity hash).
Reconstruct gross micros per dated root, with simultaneous event clocks
processed as a batch; no arbitrary tie-order priority or cross-signal offsets.
Flag configured gross/index caps. Compute sampled combined liquidation
equity only with fresh marks on all open paths; missing paths block full
equity conclusions, stale samples suppress complete drawdown reporting.
This is a diagnostic replay of the same individually modeled paths, not a
joint liquidity allocation, broker margin estimate, or portfolio order engine.

## Actual evidence still required
* Independently verify Databento entitlement and historical dates/contract
  definitions, secure private source exports, approved acquisition, actual
  DBN conversion correctness, and subsequent independent native admission.
* Choose the authenticated futures paper provider and pin real paper rules.
* Preserve independent timestamps, actual fills, account observations and
  reviewed checkpoints. No live activation is authorized.

## Private historical archive intake
`python -m scorpion.apex_archive_intake --archive PRIVATE_ZIP
--archive-sha256 HASH --member EXACT_CSV_MEMBER --out NEW_PRIVATE_JSON`

Reads a bounded private ZIP and checks the exact archive digest, unique safe
member names, non-symlink explicit CSV member, encryption and size bounds.
Never extracts files or executes bundled scripts. Reuses the existing roster
inventory parser, returns aggregate counts and content/report digests only.
Potential duplicate/correlated rows are flagged, not silently discarded.
Archive display-time precision is not original Discord receipt evidence;
no signals are admitted. Original source exports and output inventory remain
private, outside Git. Large market-data archives use a separately approved
source-specific intake workflow.

Repeat `--member` for each canonical export in a single archive. The
combined inventory rejects duplicate member selections, duplicate source
basenames and byte-identical source files. It counts correlations across
the selected exports. Exclude backups and historical subsets unless an
independent reviewer has resolved their relationship to the canonical file.
