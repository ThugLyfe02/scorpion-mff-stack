# Supervised Options King paper operator pilot

This is an additive, explicitly invoked, single-leg PAPER limit-order boundary.
It is not an unattended worker and does not change the equity or APEX strategy.
No broker credentials, account IDs, operator keys or actual execution records
belong in this public repository. No live endpoint exists in this component.

## Deployment and opening preflight

Use the dedicated options-only Alpaca paper account, not the forward equity
paper account. Confirm its account ID independently and provision rotated
`SCORPION_OPTIONS_ALPACA_PAPER_KEY` and
`SCORPION_OPTIONS_ALPACA_PAPER_SECRET` via the private host secret store.
The execution process must have direct TLS connectivity to the fixed paper
origin. No ambient proxy or redirect is accepted by the native transport.
Install the reviewed Python and SQLite WAL-fixed runtime, and the
`paper-evidence` dependency group. Use a private state directory (0700) and
umask 077. Do not enable the equity session's service or timer for this pilot.

    python -m scorpion.options_paper_preflight --account-pin ACCOUNT_ID \
      --out /private/opening-preflight.json

The preflight reads the account, complete bounded order history, open orders,
positions and exchange clock, and authenticates/subscribes/unsubscribes by
closing the read-only trade-update socket. It requires an opening-flat,
unused exclusive account; prior orders are a deliberate blocker. It emits
only booleans, time, SQLite version and blocker names, never broker responses,
account ID or credentials. No order is possible through this command.

The existing receipt journal and entry proposal function must obtain real,
owner-authorized Discord events and fresh independently sourced option quotes.
Initialize the separate OptionPaperLedger and register/prepare a reviewed
intent using the existing campaign code with the approved cap and 2%/30-40-30
rules. Do not choose a new cap or authorize an intent from this document.
A separate operator must authenticate each proposal and arm the distinct
`options-king-paper-exec` NoTradeSafetyLatch after approval. The worker has
only the operator's independently provisioned Ed25519 PUBLIC key; the signing
key must never be installed on the trading worker.

## Independent per-order authorization

Export the exact reviewed roster and current latch generation:

    python -m scorpion.options_paper_operator review-view \
      --ledger /private/options.db --latch /private/options-latch.db \
      --account-pin ACCOUNT_ID --portfolio-cap-cents APPROVED_CAP \
      --out /private/order-review.json

Independently verify deployment revision, account ownership and exclusivity,
source event, quote freshness, option contract, fees, requested limit,
inventory, risk, and latch generation. A separately operated signer signs
canonical JSON using the following exact permit fields (without signature):

- schema: scorpion.options-paper-dispatch.v1
- authority: PAPER_ONLY
- origin: https://paper-api.alpaca.markets
- account: the independently pinned account
- client_id: exact ok-prefixed intent ID
- operation: SUBMIT or CANCEL
- book_sha256: exact reviewed order roster commitment
- safety_sha256: exact reviewed latch generation commitment
- issued_at and expires_at: aware UTC ISO timestamps, validity at most 30 s

Use scorpion.provenance.canonical_json for the signed bytes and append the
64-byte Ed25519 signature encoded as hex. Keep the permit private (0600).
No signing utility is installed on the execution host. Timestamp semantics
depend on independently verified host/operator clock sync. The CLI refuses
duplicate/extra fields and non-private permit, latch or ledger files.

    python -m scorpion.options_paper_operator dispatch \
      --ledger /private/options.db --latch /private/options-latch.db \
      --account-pin ACCOUNT_ID --portfolio-cap-cents APPROVED_CAP \
      --reviewer-public-key OPERATOR_PUBLIC_KEY_HEX --permit /private/permit.json

The dispatcher checks the signed scope and expiry, the exact ledger and latch
generation, verified standard non-0DTE contract for submission, two matching
normalized account-wide order/position reconciliations, options buying power,
and the exchange clock/calendar. New buys stop five minutes before regular or
early session close. Only limit DAY single-leg buy-to-open or sell-to-close
orders are possible. No bracket, multi-leg, market order, short position or
automatic flatten scheduling is introduced here.

The complete account-order history is intentionally bounded below 500 orders.
The presence of a foreign order, missing recorded order, extra position,
fractional holding, account drift or unknown outcome refuses further dispatch.
The account must be dedicated; API calls are not an atomic broker snapshot.
No external writer may place orders concurrently.

The exact operation is committed as a one-shot claim and the reservation
becomes UNKNOWN *before* POST/DELETE. A crash, expiry, latch change or uncertain
response after that commit leaves the reservation intact; never retry the
claimed operation. Even HTTP success requires separate exact-order REST
reconciliation:

    python -m scorpion.options_paper_operator reconcile \
      --ledger /private/options.db --latch /private/options-latch.db \
      --account-pin ACCOUNT_ID --portfolio-cap-cents APPROVED_CAP \
      --reviewer-public-key OPERATOR_PUBLIC_KEY_HEX --client-id INTENT_ID

404 is not absence, and an ambiguous cancellation may remain unresolved even
if the last known order is working. External operator escalation is required.
The latch blocks both submission and cancellation; use the independent broker
operator if emergency cancellation/flattening is needed while disarmed. A
cooperative latch cannot revoke an HTTP mutation already in flight.

## Qualification limits

Synthetic tests cover authorization, latch and generation changes, foreign
orders/positions, invalid clock and buying power, durable claim, ambiguous
transport, duplicate submission, cancel, partial fill and restart. A passing
test or read-only preflight is not execution authority, deployed supervision,
real order acceptance, economic edge or live trading permission.

The provider's option/order schema must be confirmed against real response
evidence, and its WebSocket handshake is only a readiness probe: continuous
options event ingestion, independent full activity/cash reconciliation,
strategy-driven trims/adds/flattening, session closeout, and actual external
paper acceptance remain separate milestones. The initial probe does not
establish continuous WebSocket coverage or licensed market-data entitlement.
