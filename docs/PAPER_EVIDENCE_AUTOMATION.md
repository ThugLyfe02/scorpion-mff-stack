# Raw paper evidence and full-account closeout

This workflow extends the unsigned drafts introduced in PRs #15–17. Existing
PR #17 normalized CSV v2, opening-capture and round-trip commands remain available.
New source
normalization parses independently retained raw statements and receipt journals,
then verifies the resulting normalized content again before cost or round-trip
admission. Signing, operator review, source custody and actual provider access
remain outside the compiler. No command changes an order, ledger, latch or risk
policy.

## New commands and explicit activation

| Command | Purpose |
| --- | --- |
| `paper-collect-opening` | Two agreeing GET-only reads of an unused, flat, active USD paper account before the regular open |
| `paper-collect-account-activity` | Two agreeing, cursor-exhausted reads of **all** account activities through a specific post-close cutoff |
| `paper-collect-activity-revision` | Recapture the whole account activity creation window through a later cutoff, bounded to seven days |
| `paper-compare-account-activity` | Rebuild both archives and identify added, removed or changed activity IDs without changing earlier evidence |
| `paper-collect-market` | Separate pre-open Databento XNAS.ITCH/mbp-1 capture through the close, preserving original receive clocks |
| `paper-prepare-cost-source` | Parse explicit fee CSV and independent sealed market journal into reproducible cost source v3 |
| `paper-prepare-account-closeout` | Rebuild the original entry draft, reconcile every account activity and fee, then write unsigned closeout/source files |
| `paper-verify-reviewed-account-closeout` | Rebuild both files from pinned originals; permit only the review timestamp to change; enforce both existing signatures |

All three new broker collectors require `--authorize-paper-api`. The independent
market collector requires `--authorize-subscription`. These flags authorize
only that invocation. All broker URLs are fixed to the Alpaca **paper** origin;
collectors use GET exclusively. The market command uses the existing optional
Databento dependency and requires the relevant entitlement. No collection was
performed as part of implementation or CI.

Example pre-open collection (the account reference and hashes are placeholders):

```sh
python -m scorpion paper-collect-opening --authorize-paper-api \
  --account-id PINNED_PAPER_ACCOUNT --session-date 2026-12-03 \
  --out /private/opening-source.json

python -m scorpion paper-collect-market --authorize-subscription \
  --source-id INDEPENDENT_DATABENTO_COLLECTOR --session-date 2026-12-03 \
  --tickers XYZ,ABC --out /independent/market-source.jsonl
```

Run the independent market collector under separate custody from the execution
worker. Its declared symbols must cover the research candidates. Extra captured
symbols and global gap events are retained rather than removed retrospectively.
The collector is bounded to 100 symbols, 100,000 original records and the
existing bounded journal queue; expanded normalized rows are capped at 100,000.
Exceeding a bound fails collection or normalization. It does not silently
truncate or restart a source. Measure the rate for the intended universe before
running a campaign. No claim of full-session continuity is inferred from the
presence of an end record.

Opening capture must finish before the regular open and before the execution
journal begins. Keep its returned digest independently. After the campaign,
collect the existing `paper-collect-venue` archive first. Pass its `started_at`
cutoff to the full account activity collector:

```sh
python -m scorpion paper-collect-account-activity --authorize-paper-api \
  --account-id PINNED_PAPER_ACCOUNT --session-date 2026-12-03 \
  --cutoff EXACT_VENUE_CAPTURE_STARTED_AT --out /private/account-activities.json
```

Each complete activity pass first reads `/v2/account` and verifies the expected
account ID and USD currency. Native activity rows may omit `account_id`, so row
metadata alone cannot bind the response to the intended account. Any explicit
foreign row account ID also refuses. All activity pages are requested without
an `activity_types` filter. A page of
100 requires another page, including an explicit empty page at exact multiples.
Duplicate activity IDs, missing/extra archived responses, response-hash changes,
inconsistent repeat reads and exhausted pagination bounds fail closed. The
archive retains exact response bodies and requested paths, without credentials.
Two agreeing reads are not an atomic provider snapshot or proof that the
provider will never later correct an activity.

## Explicit fee statement contract

The adapter accepts this exact UTF-8 CSV header:

```csv
account_ref,session_date,venue_order_id,currency,fees_usd,rebates_usd
PINNED_PAPER_ACCOUNT,2026-12-03,VENUE_ENTRY_ORDER,USD,0.10,0
PINNED_PAPER_ACCOUNT,2026-12-03,VENUE_EXIT_ORDER,USD,0.15,0.05
```

This is **`scorpion.order-fees.csv.v1`**, a documented independent statement
contract. It is not represented as Alpaca's native CSV layout. The original
statement preparation must be reviewed against the provider's authoritative
charges and rebates. The adapter validates its actual bytes, scope, exact
column roster, per-order identities and nonnegative decimal amounts. Every
order in the original venue archive needs exactly one row, including rejected
and unfilled orders and explicit zero charges. Missing rows, repeated IDs,
foreign accounts, foreign currencies and unexpected orders refuse.

Cost normalization selects entry rows from that complete roster. Round-trip
closeout uses both entry and exit rows. Full-account activity FEE amounts must
conserve the net fee total, and opening cash plus exact fill proceeds minus
costs and fees must equal closing cash. Unknown raw fee order IDs are rejected.
When all raw fee rows name an order, every order's net allocation must match the
statement as well. Mixed or fully unallocated raw fees corroborate only the
account total; gross per-order attribution still depends on the separately
reviewed statement.
Absence of a provider FEE activity never creates an explicit zero row.

The supported activity set is deliberately narrow: original FILL activities and
USD FEE activities. Deposits, withdrawals, dividends, splits, adjustments,
unknown activity types, currency conversions and unsupported corrections block
closeout, even when their supplied amount is zero. They require a separately
reviewed accounting extension. A fee posted after the archived cutoff is not
retroactively presumed captured. If fees are not final at that cutoff or a
correction arrives later, withhold the closeout and collect corrected evidence;
matching current cash does not certify future statement finality.

## Receipt-causal market normalization

`scorpion.databento-receipt-journal.v1` uses the existing sealed journal format:

- A `market_source_start` record names the independent `source_id`, session date,
  dataset `XNAS.ITCH`, schema `mbp-1`, complete symbol roster and start timestamp.
- Interior records are the actual `DatabentoFeed` observations:
  `market_quote`, `market_gap` or `market_withdrawal`. Quotes retain
  `ts_event_ns`, `recv_wall_ns`, bid and ask. Global gaps apply to every declared
  symbol. Unknown records or undeclared symbols refuse.
- `market_source_end` records the observed-through timestamp and completion time.
  A valid existing journal byte receipt is mandatory.

The quote adapter never assigns a reconstruction timestamp as a receive time.
It rounds receive times **up** to the next microsecond and event times down,
so a quote received one nanosecond after a horizon cannot become eligible by
precision loss. Regressing receive clocks, future exchange events, crossed or
invalid prices and out-of-window observations fail validation. A gap or
withdrawal blocks fallback to an earlier quote. Existing cost-policy horizons
and freshness limits remain unchanged.

The normalized source is `scorpion.paper-cost-source.v3`; its only new top-level
field relative to v1 is `normalization`, which contains the two adapter
identities and an optional coverage-source digest. It retains raw fee and quote SHA-256 values and the existing journal/outcome/account/source
bindings. The raw market journal must differ from the execution journal.
`paper-prepare-costs` and `paper-verify-reviewed-costs` recompile v3 from the
originals and compare canonical content, so even a newly pinned modified
normalized quote is rejected. Their receipts state `raw_semantics_verified`.
Legacy v1 inputs remain supported and set that flag false. PR #17 v2 retains
its original three-column fee/seven-column quote CSV format and reproduces those
rows before setting the flag true; it does not supply v3's scoped fee statement,
receipt-journal semantics or independent coverage-original verification. V2
files are never reinterpreted as v3. Legacy Stage 2 commands verify signatures
and their existing contracts;
they do not automatically recompile missing originals. Retain the new verified
closeout receipt with any later cohort admission.

For `paper-prepare-cost-source`, provide the normal signed outcome arguments
(`--journal`, `--trust`, `--trust-sha256`, `--export`, `--source-artifact`,
`--collector-signature`, `--reviewer-signature`, `--as-of`) plus:

```sh
--outcome-draft /private/entry-draft.json --outcome-draft-sha256 ENTRY_DRAFT_PIN \
--cost-policy /private/cost-policy.json --cost-policy-sha256 COST_POLICY_PIN \
--fee-source /private/fees.csv --fee-source-sha256 FEES_PIN \
--quote-source /independent/market-source.jsonl --quote-source-sha256 QUOTES_PIN \
--collected-at ACTUAL_COMPILATION_TIMESTAMP --out /private/cost-source.json
```

The compilation timestamp must be after source collection and signed outcome
review and no later than `--as-of`. Session coverage defaults to null. To retain
an independently prepared coverage declaration, additionally pass
`--coverage-source /independent/coverage.json --coverage-source-sha256 COVERAGE_PIN`.
The file must contain exactly the existing Stage 2 `session_coverage` object.
The source includes those unchanged values and its independent digest. Pass
`--coverage-source` to the later `paper-prepare-costs` and
`paper-verify-reviewed-costs` commands as well; omitting a declared original
refuses recompilation. Stage 2 validates lifecycle, readiness, route denominator
and coverage flags. The compiler never derives a continuity attestation from
local journal bytes, and a preserved declaration alone does not establish its
truth. Both independent cost signers must review it.

## Full round-trip compilation and frozen review

`paper-prepare-account-closeout` takes the same signed outcome/draft arguments, plus
all original worker and account sources:

```sh
--audit /private/worker-audit.jsonl \
--worker-config /private/worker.json --worker-sha256 WORKER_PIN \
--risk-policy /private/risk.json --ledger /private/consistent-paper-copy.db \
--ledger-head INDEPENDENTLY_RETAINED_FINAL_HEAD \
--opening-source /private/opening-source.json --opening-source-sha256 OPENING_PIN \
--activity-source /private/account-activities.json --activity-source-sha256 ACTIVITY_PIN \
--fee-source /private/fees.csv --fee-source-sha256 FEES_PIN \
--collected-at ACTUAL_COMPILATION_TIMESTAMP \
--source-out /private/closeout-source.json --out /private/round-trip-draft.json
```

Compilation first reproduces the original entry draft from sealed journals,
worker dispositions, pinned authorization, ledger and exact venue responses.
It then checks the independently captured opening balance against the ledger,
the full account fill roster against the venue capture, explicit fees against
full account activity, exact cash conservation and closed inventory. Every exit
must match the recorded conditional intent and the operator's pinned limit.
The existing economic validator checks inventory, route timing, fill IDs and
exit deadlines. A missing unobserved chase is suppressible only after a
positively observed initial fill. Unobserved initial orders and unsupported
zero-initial/no-chase paths remain unresolved, never zero-return evidence.

The output uses the existing `scorpion.paper-round-trip.v1` schema with
`reviewed_ts_utc=null`, plus a separate source manifest binding every original
hash, the final ledger head and compilation timestamp. Both outputs are
mode-0600, fsynced and published exclusively after complete writes. A failure
between the two publications can leave a complete source manifest without a
draft; no incomplete file is presented under a final name, and no successful
receipt is returned. Select new output names when retrying that condition.

Independent reviewers set only the actual review timestamp and supply both
existing detached round-trip signatures. `paper-verify-reviewed-account-closeout`
takes the same original inputs, omits `--collected-at`, `--source-out` and
`--out`, and adds:

```sh
--round-trip-source /private/closeout-source.json --round-trip-source-sha256 SOURCE_PIN \
--round-trip-draft /private/round-trip-draft.json --round-trip-draft-sha256 DRAFT_PIN \
--round-trip-export /private/reviewed-round-trip.json \
--round-trip-collector-signature /private/collector.sig \
--round-trip-reviewer-signature /private/reviewer.sig
```

It rebuilds all normalized material, checks the frozen byte pins, rejects any
content change beyond the review timestamp, verifies both original signature
domains, and runs `reconcile_paper_round_trips`. Reports remain research-only;
no file grants training, promotion, live execution or automatic resumption.


## Later fee postings and revision surveillance

The native API filters account activities by **creation time**. A nontrade fee's
creation date can be the UTC day after the trade, while its `date` field can
represent the transaction or settlement date. Therefore, repeatedly requesting
only the original cutoff can miss later-posted fees. This distinction is stated
in Alpaca's [account activities API reference](https://docs.alpaca.markets/us/reference/getaccountactivities-2)
and [activity object documentation](https://docs.alpaca.markets/us/docs/account-activities).

The revision collector requests the full original-midnight-to-later-cutoff
creation window, repeats the account identity check and cursor-exhausted pass,
and retains all rows, including later-day activity and unsupported types:

```sh
python -m scorpion paper-collect-activity-revision --authorize-paper-api \
  --account-id PINNED_PAPER_ACCOUNT --session-date 2026-12-03 \
  --cutoff 2026-12-04T22:00:00+00:00 --out /private/revision-source.json

python -m scorpion paper-compare-account-activity \
  --account-id PINNED_PAPER_ACCOUNT --session-date 2026-12-03 \
  --previous-source /private/account-activities.json --previous-source-sha256 PRIOR_PIN \
  --current-source /private/revision-source.json --current-source-sha256 LATER_PIN \
  --as-of 2026-12-04T22:05:00+00:00 --out /private/activity-revision-review.json
```

A later capture must follow the earlier observation and use the same or a later
cutoff. Both artifacts are replayed from pinned raw responses before comparison.
The report binds every changed activity ID to old/new canonical row digests and
retains the signed fee delta when representable under the existing decimal
contract. Changed or removed rows, newly posted fees and unsupported corrections
produce `REVIEW_REQUIRED`. A row-order-only difference does not. Malformed fee
amounts remain visible with an unknown amount, never a fabricated zero.

The report cannot allocate an untagged later fee to the original session merely
from its settlement date. Later-day trades and other added activity also require
review; the tool does not silently filter them out. It never mutates the ledger,
old archive or independently signed closeout. Review the recorded revision,
collect the appropriate corrected account evidence and submit a new independently
reviewed result before reusing conclusions whose inputs changed.

`NO_CHANGE_OBSERVED` means only that the two bounded snapshots agree by activity
ID and full row content. Comparing two later matching snapshots cannot clear an
earlier review requirement; `clears_prior_review_requirements` is always false.
`certifies_provider_finality` and
`certifies_session_fee_allocation` remain false, as does order/training authority.
The full-account draft receipt also exposes `certifies_provider_fee_finality=false`.
A matching account balance at close and two agreeing GET reads cannot guarantee
that the provider will never post another fee or correction.

The revision window is capped at seven calendar days after the original regular
close, 20 pages per pass and the existing raw-byte bound. This is a bounded
observation tool, not a universal statement-finality horizon. No schedule,
background polling service or real provider request is enabled by installing it.
