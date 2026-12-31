# Screenshot execution refresh and private intake

## Private operator intake

Run on the dedicated private host, with an existing owned 0700 inbox and
an owned 0600 file containing an independently generated 64-character lowercase
hex token:

```
python -m scorpion.screenshot_intake_console \
  --private-inbox /private/scorpion/inbox \
  --token-file /private/scorpion/intake-token \
  --port 8765
```

The service binds only 127.0.0.1, is intended for an authenticated SSH tunnel,
and accepts only a bounded PNG from the exact loopback origin with a bearer
token. Its page contains no private data until a successful authenticated upload.
It stores the same immutable, content-addressed image and provenance receipt
as the CLI. It has no broker, ledger, source-signer, or order endpoint.
Do not publish the port or proxy it to the public internet. The simple
single-process server is not a production multi-tenant service. Keep the inbox
separate from execution files and enforce host-level disk quotas/retention.

## Quote renewal without price chase

The original source and OCR/quote evidence still require independent signed
admission. The broker-review CLI now optionally accepts
`--refresh-quote PRIVATE_SIGNED_QUOTE_FILE`. The source deadline, original
contract, maximum price and original maximum quantity remain fixed even if
the original quote expires while the broker verifies the account and contract.
A new signed quote is required after broker verification; its observed ask
may not exceed the initial cap, and size can only reduce the candidate
quantity. The optional mode does not authorize a live order. The default
without a refresh file remains the original strict expiry behavior.

The reservation and final dispatch must consume different quote IDs, with
strictly increasing event time; the final quote still occurs after slow
broker reconciliation. The same private journal head, independent operator
permit, portfolio cap, latch and one-shot durable claim are mandatory.
A new quote does not extend the original source deadline or renew an operator
permit. The journal-head lease is conservative; unrelated appends can still
block dispatch. The operator must not bypass that protection.

## Durable evidence and observability

For new reservations with refresh and new tagged dispatch claims, the
separate ledger receipt table persists the complete canonical signed quote
envelope, quote ID, event/decision/deadline timestamps and receipt hash.
A duplicate quote across reservation or dispatch is refused. Execution
views verify receipt hashes, and the reservation receipt is included in the
signed book commitment. Existing historical claims with only an ID cannot
be retroactively upgraded to full receipts and remain distinguishable by
absence of receipt. The ledger is trusted local storage; its hash alone is
not a signature or protection against a privileged rewrite of the entire
database. The upstream validator authenticates the quote before receipt
storage.

The execution observatory exposes counts and p50/p95/max quote age at the
reservation/dispatch decision and paired decision intervals. These are
observed local decision-age measurements, not broker network latency,
execution fill quality, realized P&L, or evidence of alpha.

## Remaining deployment/qualification

This code is paper-only. A private host, independently verified source
metadata, entitled market-data producer, quote signer, risk cap, reviewer
keys and continuous broker reconciliation/cancellation/flattening monitor
are still needed for an external paper campaign. The browser upload is not
yet automatically connected to the independently operated provenance
signer or quote collector. No live endpoint, automatic real-money activation,
or claim of profitable outcomes is introduced.
