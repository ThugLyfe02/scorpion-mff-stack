> Follow-up implementation: [Paper assurance and research lab](PAPER_ASSURANCE_LAB.md)
> extends this PR #17 baseline while preserving its commands and formats. It
> adds stronger custody, original-source normalization, full account closeout,
> failure rehearsals and evidence-acquisition planning.

# Paper intelligence closeout — operator protocol

Stacked on PR #16. All commands are paper-only or research/recovery-only.
Do not activate live trading, change operator-pinned exits, loosen quote
freshness, turn a failed cancellation into a retry, or authorize training.

## Execution

Run `python -m scorpion paper-storage-check` on the deployment host.
SQLite's WAL-reset corruption bug is documented at
https://sqlite.org/wal.html#the_wal_reset_bug ; the upstream fix is present in
3.51.3 and later supported releases and backports 3.44.6 and 3.50.7.
The explicitly authorized worker now refuses versions outside these
supported upstream release series. A distributor backport with a different
version is not recognized. The check is not disk or deployment certification.

The worker-local prefix reader always reads and hashes every committed disk
byte. It validates the historical prefix against its in-memory digest before
decoding only newly appended records. This reduces repeat JSON decoding, not
full-file I/O, cryptographic hashing, or full feature scans. The final seal and
standalone/manual verification keep existing complete verification. Do not
share the cache across sessions or untrusted code; it is process-local.

Optionally add `--paper-stream-hints` to the previously authorized worker
invocation. Fixed wss://paper-api.alpaca.markets/stream, TLS, no proxy/redirects,
auth then listen to trade_updates, bounded frames, reconnect backoff.
See https://docs.alpaca.markets/us/docs/websocket-streaming .
Generation counters prevent lost notifications while REST reconciliation runs.
Hints are coalesced and have a four-second cooldown; the original periodic
and deadline reconciliation cadence remains, so this may add rather than
reduce REST requests. No order payload is sent, and no event directly mutates
positions or releases reservations. Broker interoperability and API quota
need authenticated paper-environment verification.

Shutdown accumulates audit/latch errors and still attempts known-order
cancellation and final reconciliation. If venue or CAS operations fail,
manual reconciliation is still required; no unknown head is adopted.

## Checkpoint witness (separate custody)

Keep the Ed25519 private key (raw 32 bytes, mode 0600), witness SQLite DB,
latest signed receipt, and pinned public key on a distinct operator-controlled
host. Keep them out of Git, the optimizer and the worker. No hosted witness
or automatic network transfer is included. Use an approved private channel.

1. Export the ledger extension from the last retained sequence/head using
   `paper-checkpoint-export --ledger ... --policy ... --policy-sha256 ...
   --anchor-sequence ... --anchor-head ... --out ...`. Genesis is sequence
   0 with 64 zeroes as the head. Retain the returned extension digest.
2. Independently verify the extension and commit its signed receipt using
   `paper-checkpoint-accept --policy ... --policy-sha256 ... --extension ...
   --extension-sha256 ... --witness-state ... --witness-key ...
   --previous-receipt-sha256 ... --out ...`. Genesis uses 64 zeroes as the
   previous receipt pin; later submissions require the latest retained receipt.
3. Verify with `paper-checkpoint-verify --policy ... --policy-sha256 ...
   --receipt ... --receipt-sha256 ... --public-key-hex ...`. Preserve the
   returned sequence/head for paper-recovery-audit.

Exact payloads are included in extensions; treat these as sensitive.
The witness checks cryptographic continuity, not the economic semantics
of every event or independent physical custody. An identical lost-response
retry returns the same committed receipt. A stale external receipt pin,
fork, invalid signature or clock regression refuses. Loss/rollback of both
the witness database and all external receipt pins is not detectable.

## Evidence compilation

Use the prior signed-entry workflow. Before the opening bell, collect a
separate opening artifact with `paper-collect-venue --pre-open` and the
existing policy/API authorization options. This requires an opening-flat
exclusive account, no orders or fills, and pre-open completion. Keep the
post-close artifact separately; exact response bytes remain private.

`paper-normalize-cost-source` takes the existing signed outcome arguments
plus the original unsigned outcome draft/pin, explicit entry fee CSV and
quote CSV with externally retained SHA-256 pins, --market-source-id,
--through, --collected, --attest-complete-fees, and --out. Optional
--coverage and --coverage-sha256 take the existing session coverage schema.
The explicit CSV interchange headers are:

```text
venue_order_id,fees_usd,rebates_usd
quote_id,ticker,event_ts_utc,received_ts_utc,kind,bid,ask
```

The fee CSV must cover each observed entry exactly once; explicit zero is
permitted, a blank is not. Quote kind is QUOTE, GAP or WITHDRAWAL (the latter
two have empty prices); source and receipt clocks are independently
observed. Include the preplanned benchmark ticker. Preserve original
source records; this is a strict CSV adapter, not a general broker statement
parser or a licensed market feed downloader. The new v2 normalized source
reproduces directly from CSV in paper-prepare-costs and
paper-verify-reviewed-costs; legacy v1 remains supported.

Round-trip source manifest (independently pinned and attested):
```json
{
  "schema": "scorpion.paper-account-activity.v1",
  "authority": "RESEARCH_ONLY",
  "account_ref": "ACCOUNT_UUID",
  "session_date": "YYYY-MM-DD",
  "opening_source_sha256": "OPENING_ARCHIVE_PIN",
  "closing_source_sha256": "CLOSING_ARCHIVE_PIN",
  "fee_source_sha256": "ALL_ORDER_FEE_CSV_PIN",
  "observed_through_ts_utc": "UTC_CUTOFF",
  "collected_ts_utc": "UTC_COLLECTION_TIME",
  "complete_account_activity": true,
  "no_nontrade_cash_movements": true
}
```

Do not set completeness flags without independent review of all account
activity (including nontrade cash events). The compiler checks the flags
and exact cash conservation, not the provider's underlying activity history.
Supply all order fees, including exits. Use paper-prepare-round-trip with
the signed entry arguments plus --outcome-draft/--outcome-draft-sha256,
--opening-source/--opening-source-sha256, --activity-source/
--activity-source-sha256, --fee-source, --audit, --worker-config/
--worker-sha256, --risk-policy, --ledger/--ledger-head, and --out.
Recompilation rechecks entry evidence against the original venue archive and
sealed worker/source journal, opening cash against ledger genesis, all-order
fees and exact opening/closing cash, and exit fill identities. A nonflat,
unknown or inconsistent account cannot produce a clean result.

The draft has a null review timestamp. Independently review and sign the
exact finalized export under the existing round-trip signature domains.
Use paper-verify-reviewed-round-trip with the same source arguments, plus
--round-trip-draft/--round-trip-draft-sha256, --round-trip-export and
--round-trip-collector-signature/--round-trip-reviewer-signature.
Only the review timestamp may change. The existing reconciliation engine
still determines whether the result is admissible. Legacy cohort commands
do not themselves recompile these new drafts; retain their verification
receipts before research admission.

## Preregistered research closeout

Pin before the cohort opens:
```json
{
  "schema": "scorpion.paper-closeout-plan.v1",
  "authority": "RESEARCH_ONLY",
  "cohort_sha256": "COHORT_PIN",
  "registered_ts_utc": "UTC_TIME",
  "benchmark": "SPY",
  "horizon_seconds": 900,
  "delay_seconds": [0, 30, 60, 120, 300],
  "markout_seconds": 60,
  "minimum_prior_sessions": 5,
  "max_mark_age_ms": 2000
}
```
These values are examples only. The quote input index uses schema
scorpion.paper-closeout-quotes.v1 with sessions rows containing session_date
and quote_csv relative to its directory. Use paper-research-closeout
--plan ... --plan-sha256 ... --cohort ... --inputs ... --trust ...
--cost-policy ... --quote-inputs ... --as-of ... . The original cohort
verification, signed cost and entry artifacts, prospective calendar and
source quote hashes are rechecked. No invented fills or prices.

The delay curve evaluates fixed-beta=1 relative midpoint changes from
signal receipt plus a pinned delay to a common future horizon, among
recorded initial intents, not all possible signals. Use identical complete
routes across delays with equal-session averaging. The first crossing below
half of positive baseline opportunity is a grid diagnostic, not a fitted
exponential half-life. Missing quotes/benchmark or incomplete sessions stay
visible. This is not causal alpha, realized counterfactual execution, or
evidence that an order would fill. Individual actual buy-fill markouts
separate fill-to-future-mid from contemporaneous-mid-to-future-mid.
Cost decomposition preserves timing, within-leg, fee and opportunity
components and verifies exact sum to implementation shortfall.

The fill challenger uses only prior sessions whose labels are independently
reviewed at least 24 hours before the target session opens. Fixed spread
buckets (25 bps cut), role-specific equal-session beta-style shrinkage and
a minimum number of prior sessions are deliberately simple. Compare paired
Brier losses on known labels; retain every unobserved/censored target.
These are retrospective prequential diagnostics, not a trained, promoted
or qualified trading model. The paired Brier gain is a realized predictive
skill diagnostic, not a causal allocation-yield estimate; the existing
realized learning-yield ledger requires its own independent attribution
and accepted-truth lineage. No automatic feedback or GPU allocation.

External activation, real order and fee evidence, raw provider integration,
performance validation and independent qualification remain mandatory.
