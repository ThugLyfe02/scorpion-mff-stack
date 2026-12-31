# Options King execution qualification, wave 2

Independent receiver, paper options evidence and cross-asset review are bounded
components in PR 22. They do not change the frozen forward shares campaign.

## Artifacts

- `options_king_publisher.py`: verifies the exact owner-signed envelope; pinned
  grant, freshness, event chronology, author/channel scope, duplicate fields,
  bounded bytes, and receipt callback. There is no Discord retrieval or access
  bypass, no receiver daemon, and no MFF authorization is implied. An operator
  must provision the grant, TLS receiver, and an isolated durable raw writer.
- `options_paper_probe.py`: fixed Alpaca paper HTTPS origin, GET-only account,
  individual option contract, and exact campaign order lookup. Dedicated
  `SCORPION_OPTIONS_ALPACA_PAPER_KEY` and
  `SCORPION_OPTIONS_ALPACA_PAPER_SECRET` environment variables only. Pin the
  actual account identifier privately. No redirects, live address, POST,
  implicit absence from 404, or credentials in diagnostics. Verify option
  permissions, standard multiplier and size, symbol, side, expiry, strike and
  scope. Broker schema mismatches refuse admission, not relax the checks.
- `options_paper_ledger.py`: isolated SQLite FULL-sync reservation and review
  ledger. Call equity is frozen at 2%; stages enforce 30/40/30 and one use each,
  conservative limit-price-plus-fee reservations and a campaign-wide gross
  commitment cap (not a mark-to-market or maximum loss measure). Unknown
  outcomes block review and new proposals until reconciled. Long inventory
  prevents overlapping sell reservations, even with partial fills. Repeated
  evidence is idempotent; conflicting event economics, accounts, broker IDs,
  quantities, status and cumulative fills are rejected.
- `options_futures_review.py`: APEX matched contract-window and integer-tick
  stress review. Separate futures margin and stress cap plus combined
  options/futures stress cap. No assumed hedge credit, automatic order sizing,
  venue, permission escalation or submission. A passing row remains research
  only; stress assumptions and margin must be independently sourced.

## Explicit limits and activation gates

The ledger tracks proposed/reviewed intents and cumulative read-only evidence.
It does not dispatch orders, verify operator identity or signatures on review
references, persist full broker source bytes or reconcile the complete account
position roster. The current upper-bound budget does not recycle exited
premium. Before a new paper order is authorized, an independent operator must
verify the signal generation, stage trigger, fresh quote, exchange calendar,
account and complete broker reconciliation, current permissions and safety latch.
A real paper POST adapter and broker-stream reconciliation must be separately
qualified, not enabled merely by passing this suite. No futures venue has
been selected or authenticated.

MFF must authorize the feed; publisher grants are not user-session tokens.
Store the key only in authorized secret management, never in this public
repository. The HMAC verifier supports a separately provisioned publisher
and leaves durable deduplication to the existing receipt writer. Runtime should
acknowledge only after durable capture; storage failures propagate. Publisher
key rotation, receiver deployment, and restart reprocessing need a runbook
and real witnessed deployment.

## Focused qualification

Existing Options King tests plus new tests exercise key admission, tampered
and stale messages, scoped capture, replay, write failures, account pin,
case-sensitive exact contract metadata, no POST, order status normalization,
concurrent reservations, restart/retry, ambiguity, terminal regressions,
partial-fill sell availability, and futures aggregate stress and roll windows.

Local tests are synthetic and require no secrets. The full repository CI
is the next gate; remote paper observations and broker submissions remain
unverified until authorized external campaign evidence exists.
