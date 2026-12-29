# APEX XXXIII — external futures access and one-shot supervised demo canary

This change supplies an actual REST client, not a venue simulator. It has not
been exercised with a real credential or authenticated account. No live order
endpoint is enabled. Do not connect a live token to a demo dispatch account,
share a token in chat, or place real funds at risk on the basis of synthetic
tests. The existing protected shadow reservation remains a local journal record.

Provider references:
- https://api.tradovate.com/ — separate demo/live hosts and Bearer tokens.
- https://github.com/tradovate/example-api-js — provider examples, including
  order payload fields and automated order designation.
- https://github.com/tradovate/example-api-faq/blob/main/docs/RestApiVsWebSocketApi.md
  — REST lookups and WebSocket user sync distinctions.

Actual permission, schema, contract identifier, account identity, rate limit,
history retention and supported order fields require account-level verification.
Provider fields not matching the narrow parser fail closed. In particular,
an empty order/fill list is not evidence of complete historical activity.

## Operator prerequisites

- A dedicated Tradovate demo account with API rights and one micro contract
  canary approval; a distinct live *read-only* token if assessing live readiness.
  Confirm entitlement and funded-account rules directly with the provider.
- Pinned account numeric ID/name, dated contract mappings including broker
  contract numeric IDs and active validity windows. No continuous symbols.
- Fresh independent market quote and observer, account reviewer, custodian and
  market-data reviewer keys. Keep private keys and access tokens outside Git.
- A protected Wave XXXI one-micro paper campaign reservation and a freshly
  independently signed checkpoint after that reservation.
- A single private durable outbox for the approved account/policy/campaign, an
  externally retained outbox head, and an operator present to manually cancel
  or flatten demo exposure via the broker UI. A Day limit may remain working.
  Automatic cancel, flatten, bracket orders and continuous venue monitoring
  are not implemented in this wave.
- An operator halt path; presence disables the next demo dispatch. It is a
  local cooperative control, not a broker-side kill switch or cancellation of
  an already transmitted order.

## Commands

`python -m scorpion.apex_wave33_cli MODE --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --out NEW_PATH [--outbox DB]
[--journal DB] [--archive DB] [--halt PATH]`

All data files are hash-pinned. All outputs are private and exclusive. Use
RESEARCH_ONLY except the explicitly supervised demo dispatch command, which
requires SUPERVISED_DEMO_CANARY_ONLY. Venue policy is presealed by custodian
under domain apex-venue-policy; it fixes environment, account, campaign,
instrument mappings and freshness/spread/limit price bounds.

1. **probe**: reads account/list, exact contract/find, position/list and order/list
   twice, checks account and contract identities, samples stability, hashes
   raw responses (does not retain other-account payloads). Live uses GET only.
   Load the approved short-lived access token through the local environment
   SCORPION_TRADOVATE_DEMO_TOKEN or SCORPION_TRADOVATE_LIVE_READ_TOKEN. No
   credentials are accepted in input JSON, command arguments or reports.
   Transport uses fixed HTTPS origins, no redirects, no proxy, bounded JSON
   responses and no retries. An unrecognized working order status blocks.
2. **init**: exclusively initializes the one-attempt demo outbox. Pin genesis
   independently. Separate database copies cannot guarantee exactly-once
   delivery across processes or machines; use one designated operator and
   one durable outbox. No assumption of provider-side clOrdId idempotency.
3. **prepare**: verify actual protected journal including past gate proof and
   fresh checkpoint; require the last event to be one new MNQ/MES contract
   reservation, no other working/open risk. Independent observer signs probe
   digest using apex-venue-observation. Market reviewer signs
   (venue policy digest, Quote) using apex-demo-quote. Quote and limit collar
   use integer ticks. The resulting demo ticket binds every evidence digest,
   exact client identity, limit price, account and earliest expiry.
4. **dispatch-demo**: account reviewer signs ticket digest using
   apex-demo-transport-permit. Re-run the venue read probe after that permit,
   require identical current order/position state, hold journal write lock,
   rederive ticket from actual journal, write durable SENDING before one
   real POST order/placeorder to *demo*. The order is one micro contract,
   automated-designated Day limit. Unknown response, timeout, HTTP error or
   application error prohibits retries. Breakdowns in local result persistence
   leave SENDING_UNKNOWN_NO_RETRY. No claim of broker-side idempotency.
5. **inspect** checks retained outbox head. **recover-inspect** permits read-only
   discovery if the process crashed before returning the head; it does not
   recover an externally lost anchor or permit a second dispatch. Never
   create a replacement outbox to repeat an unresolved request.
6. **reconcile** uses fresh, independently signed current broker read state.
   Matching a returned order ID or client ID is evidence of order visibility,
   not a fill or guarantee of terminal state. A missing order is not proof
   that the request failed. Manual broker reconciliation is required.
7. **history-bridge** accepts a bounded independently normalized, signed, declared
   complete demo account export containing order identities and fills. It
   rechecks the transported reservation against the journal hash-chain prefix,
   validates exact intent, limit price, quantity, fees and clocks, and proposes
   the next ACK or FILL observation. The observer must independently verify,
   sign, and append that event via the existing journal API. Do not invent
   a fill, cancellation or rejection. The scoped one-entry bridge deliberately
   blocks other order activity; full account export, manual flatten lifecycle,
   venue WebSocket continuity and fee reconciliation are separate requirements.
8. **live-readiness** joins actual archived paper evidence, candidate strategy
   roster, fresh signed live GET probe and eight separately attested operational
   requirements. Reports readiness gaps and always includes explicit live
   activation blockers. There is no live dispatch code or automatic switch
   from DEMO to LIVE. Provider history, collateral, mandate and regulatory
   obligations must be verified by the operator.

## Verification

Synthetic regression tests include fixed origin rejection, live POST denial,
current-state changes, stale/expired reservation, concurrent consumers, timeout
and crash after durable send record, HTTP 200 application failure, unknown
order state, outbox head rollback, exact contract mapping, price collar and
external history proposal. They do not test a real broker account or returns.

Run: PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q.
