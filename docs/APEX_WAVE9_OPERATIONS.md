# APEX IX — paper lifecycle and independent intraday marks

Research-only paper shadow. No brokerage transport, order transmission,
live credentials, activation or actual provider verification. Wave VIII
exact-head CI #719 passed.

## Durable paper-order ledger
The campaign pins account, venue, paper environment, strategy/holdout
identities, dated contracts, intent roster, expiry and aggregate micro
equivalent cap. ACCOUNT_REVIEWER signs campaign (apex-paper-campaign).
PAPER_OBSERVER is independently pinned; all events are domain-separated
apex-paper-order-event claims signed by the reviewer for reserve/cancel
request and observer for acknowledgements/fills/cancel confirmations/
rejections/ambiguity. Event chain enforces exact sequence and predecessor.
Every SQLite append uses BEGIN IMMEDIATE and FULL synchronous durability,
replays all prior rows and signatures, and refuses occupied-sequence
conflicts. Exact retries are idempotent. Keep bounded private files on a
trusted filesystem and independently retain external signed checkpoints
(apex-paper-order-checkpoint, Checkpoint). A valid prefix is not a current
head checkpoint. Local storage alone cannot prove absence of rollback.

RESERVE records a hypothetical / supervised intent; it never transmits
to a venue. Full residual entry quantity remains reserved until a signed
terminal event or execution. Partial fills transfer reservation to open
risk; cancellations remain pending until confirmed. Opposite accounts
are not involved here. Exit reservations are reduce-only against observed
fills, including when frozen or after intent expiry while the contract
remains active; late fills result in permanent campaign freeze and do not
qualify through the existing paper rules. Ambiguity permanently freezes
new entry risk, but later observations and reduce-only exits can be recorded.
No auto-recovery or auto-flatten; a human must reconcile real venue state.
A fill before acknowledgement, conflicting terminal observation,
nonmonotone execution for one intent, or unknown provider event needs
manual normalization/review; never invent event order. A refused update
does not automatically write AMBIGUOUS; operator must freeze and record
the observed ambiguity. No provider authentication or network exists here.

## Sampled intraday marking
The independent paper observer signs (scope, broker marks), domain
apex-paper-broker-marks. Independent MARKET_DATA_REVIEWER signs (scope,
book marks), domain apex-paper-quote-marks. Scope = (campaign hash, audit
digest, policy digest). All marks cover fixed start/end and a declared
maximum gap. Account starts/ends flat; entire fill roster must fit.
Broker gross and acknowledged working-order counts are compared to the
journal; unacknowledged orders or exact order/mark time ties are unknown.
Quote marks must be strictly available before sample; stale/missing
quotes, late fill observations, mark discrepancy and mismatch block.
Liquidation uses signed fills, side-specific bid/ask, exit stress and
fee reserve. Compare against observed broker equity independently, not
as identical marking conventions. Track both adverse sampled high-water
drawdown and fixed opening-relative loss barriers. Final cash must match
broker net exactly. No continuous observation loss bound; gaps and
between-mark events may conceal worse outcomes. Signed evidence is
not a proof of actual venue or market-data origin.

## Integrated evidence
The reconcile command requires the independently normalized provider
journal and full provider fill list to exactly match persisted lifecycle
fills. It verifies original Wave V account-rule, intent and execution-export
claims, reconstructs legacy PaperQualification, and independently samples
intraday marks. The mark policy cannot be more lenient than the pinned
paper loss barrier and must use the same trailing/static convention.
Both components and final cash must agree; output is human review only.
The integrated report does not replace or automatically advance the
Wave VIII native readiness dossier. Broker connectivity, continuous intraday
risk and real account rule verification remain outstanding.

## CLI
python -m scorpion.apex_wave9_cli MODE --journal private.sqlite \
  --input evidence.json --input-sha256 SHA --trust trust.json \
  --trust-sha256 SHA --out new-report.json

Input top-level authority RESEARCH_ONLY. Fields common to all modes:
campaign, approval, observer_key (key id in separately pinned registry).
* init: common only; exclusive fresh private database.
* audit: checkpoint and checkpoint_claim, both null if absent.
* append: audit fields plus event, claim, now_ms. Every event is signed.
* marks: audit fields plus policy, broker, books, mark_claim, quote_claim.
* reconcile: marks fields plus journal, provider_fills, journal_claim,
  rule, rule_claim, intent_claim.
Fresh report file mode 0600. If report writing fails after an append,
audit and use exact retry; do not create duplicate reservations.
All SDK/venue work still occurs outside this module. No paid acquisitions
or actual paper/live trades have been executed.

## Regression
PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q
