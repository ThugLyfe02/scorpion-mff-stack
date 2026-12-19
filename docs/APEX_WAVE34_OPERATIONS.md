# APEX XXXIV — supervised futures order management

## Scope and release boundary

Wave XXXIV extends the existing protected one-micro Tradovate demo path.
Live is still read-only, and no live write route is introduced. Neither an
HTTP 200 response, a socket event, a signed assertion, nor passing CI proves
venue-side protection, execution quality or profitability. No funded account
automation is assumed eligible. No authenticated external execution was
performed during development.

The legacy naked one-shot demo route remains available for existing Wave
XXXIII tests and operations; use the new native bracket route for the next
supervised campaign. Do not use either route on an account shared with manual
traders or another order writer.

## Native bracket admission

* Use the existing Wave XXXIII protected reservation and prepare command.
* Create a bracket JSON document with ticket_sha256 = canonical stable hash
  of the **complete** issued ticket, stop_ticks, target_ticks, buffer_cents
  and stress_budget_cents. Prices are integer quarter-point ticks.
* Reviewer signs the bracket under apex-demo-bracket-permit, in addition to
  the existing apex-demo-transport-permit.
* The stress budget cannot exceed the protected reservation; nominal risk is
  distance in ticks times the micro's tick value plus a positive buffer.
  This is **not** a maximum realized loss. Gaps, stops, slippage, fees,
  rejected child orders, venue faults and liquidation delay can exceed it.
* Use apex_wave33_cli dispatch-bracket with the existing input fields plus
  bracket = {bracket: ..., claim: ...}, authority SUPERVISED_DEMO_CANARY_ONLY,
  exact trust and input hashes, protected journal, unused outbox and halt path.
* The protected outbox records the full signed bracket prior to the native
  demo order/placeOSO request. Old outbox encoding is retained for unbracketed
  attempts. No retry after crash, timeout or ambiguous response.
* OSO/OCO linkage, activation, order types, child quantity, actual TIF and
  cancel behavior must be verified on this exact broker/account in demo
  before relying on protection. This adapter requests native OSO; it does
  not prove the parent/children were accepted or linked.

## Account stream

Run python -m scorpion.apex_wave34_cli ws-monitor with a policy, custodian
seal, pinned user_id, seconds (1–120), and external trust registry.
Input authority RESEARCH_ONLY; use --input-sha256 and --trust-sha256, and a
new --out. The access token is read only from the environment. Demo origin is
fixed; live origin is allowed only for read monitoring. The CLI returns a
bounded normalized capture plus a subsequent REST probe and disagreement
reasons. No account stream request can submit trades.

The socket protocol implements open, authorize, user/syncrequest, heartbeat,
snapshot then props events. It retains normalized order/position state and
hashed execution event identities, not raw account events or credentials.
An unknown execution order, invalid JSON, duplicate conflicting fill,
deletion, malformed frame, disconnect, redirect or inactivity degrades the
session. Reconnect is a fresh epoch, not proof of gap-free history. This is a
conservative protocol implementation to be validated against an authorized
actual account. If provider responses differ, stop rather than loosen checks
blindly. Current REST equality is not proof of a complete historical fill
stream. The captured user identifier is externally supplied, not discovered
or treated as authority to other accounts.

## Deadline and halt management

Recovery grant fields: policy_sha256, outbox_head_sha256, contract_id, owned
(an ordered list of exact order IDs, roles ENTRY/STOP/TARGET and client IDs
where available), observed_ms, deadline_ms, expires_ms, and nullable
native_liquidation_evidence_sha256. A reviewer signs the grant with domain
apex-demo-management-grant. The reviewer must independently inspect venue
linkage and verify child IDs, roles, quantities and account. The current
REST projection does not expose the provider's parent/child linkage; the
grant is the reviewer's explicit attestation, not cryptographic proof of
broker linkage. Native liquidation evidence must refer to a reviewed demo
transcript demonstrating the provider's account/contract-scoped
cancel-and-liquidate behavior, including fill/cancel races. The field is an
evidence pointer, not automatic transcript verification; leave it null until
the actual experiment is performed and reviewed.

Use a dedicated account with exclusive order writer, one scoped contract,
one protected reservation and one management ledger. Record the outbox
checkpoint independently. Run manage-init once with outbox_head, grant and
grant_claim, a distinct --ledger, and authority RESEARCH_ONLY. The ledger
must be on durable local storage; protect process permissions and archive
its externally retained head. Never initialize a new ledger to retry a
previous action. Run manage-preview with the same inputs plus a fresh
signed observer REST probe and --halt. For manage-step add expected_head,
use authority SUPERVISED_DEMO_RECOVERY_ONLY and a token. The CLI performs a
fresh comparison against the independently signed observation, persists the
action, performs a last-moment REST comparison, then executes at most one
native action. The process can be invoked by an operator-controlled scheduler
using a fresh independently signed input each time. There is no deployed
scheduler, autonomous observer signing service or always-on watchdog yet.

Before the deadline, the default is MONITOR. At/after the deadline or when
the explicit halt path exists:

| Observed condition | Action |
| --- | --- |
| Flat and scoped working parent/child | Cancel one, parent first |
| One micro open and native semantics independently admitted | Native contract liquidation |
| One micro open without admitted native behavior | Operator escalation; retain protection |
| Unknown order status, unrelated positions/orders, missing ownership, stale probe | Operator escalation |
| No visible open position or working orders | Flat observed, not historical proof |

A liquidation is never implemented as an opposite-side market order. No
protective leg is independently canceled while a position is observed open.
A provider may fill between read and cancel; last-moment reads reduce, not
eliminate, this race. If native liquidate semantics are not demonstrated,
the system will not guess. An independently supervised manually accessible
broker terminal is mandatory fallback. Never assume a network outage or
local halt means an account is flat.

A management receipt is not confirmation. Require a new signed observation
after the receipt, terminal status for the canceled order or zero net
position after liquidation, before progressing. Crash, ambiguous response,
missing identity, expired grant, checkpoint mismatch and repeated action
freeze the local management path. Use manage-recover-inspect to diagnose,
not to resume writes. A new recovery grant or a cloned database is not a
safe retry mechanism; use human reconciliation and independent checkpoints.
SQLite serializes local writers only, not cloned journals or other hosts.

## External acceptance and access checklist

1. Ben and Ryan select a dedicated Tradovate demo account, its account name,
   account ID, authorized user ID, account ownership and API entitlement.
   Supply a secret through the intended runtime's secret store as
   SCORPION_TRADOVATE_DEMO_TOKEN. Never include access tokens in JSON,
   command-line flags, source, Discord or CI output. Live read only has a
   separate SCORPION_TRADOVATE_LIVE_READ_TOKEN and separate sealed policy.
2. Confirm source rights for CME data, real-time entitlement, dated contract
   IDs, rollover policy and trading permissions. Resolve continuous chart
   symbols to actual dated contracts; do not send continuous symbols to venue.
3. Independently select custodian, reviewer, observer and market-data reviewer
   keys. Exchange public keys, not private signing keys. Define one micro,
   daily/week loss and drawdown limits, max risk, time windows, session and
   event restrictions, emergency owner, alerts, and human fallback.
4. Authenticate read-only demo preflight; confirm account, order visibility,
   positions and dated mappings. Compare WebSocket snapshot and REST. Test
   credential expiration, disconnect, reconnect and provider rate limits.
5. In a supervised demo session, verify OSO/OCO linkage, child sides and
   quantities, stop activation, child rejection, cancellation races,
   partial-fill behavior where applicable and native liquidation semantics.
   Save broker acknowledgments/fills and independent observations.
6. Test deadline, operator halt, stale data and network interruption. Verify
   all open orders and positions through the broker frontend, and prove
   terminal reconciliation. Inspect outbox and management checkpoints.
7. Only after the campaign completes evaluate live read-only readiness with
   the existing Wave XXXIII gate, accounting for commissions, slippage,
   data delay and stress. Live writes remain unimplemented and unauthorized.

## Local testing

PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py'

This exercises deterministic fake-provider fixtures; no external credentials or
external orders in CI. Full repository CI is separate.
