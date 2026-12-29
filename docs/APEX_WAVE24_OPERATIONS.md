# APEX XXIV — supervised shadow reservation compare-and-swap

This wave closes a local time-of-check/time-of-use gap. It NEVER connects
to a broker, sends an order, moves money, issues live trade instructions or
asserts expected profit. A shadow reservation represents journal bookkeeping,
not an order or permission to transmit one.

## Flow

The Wave XXIV CLI reconstructs Wave XXIII's dossier and Wave XIX verdict at
the declared review time from actual signed evidence and actual journal.
The named account reviewer must separately sign the exact dossier, verdict
and proposed shadow event. Domain: apex-reviewed-shadow-reservation;
payload: stable_hash((dossier, verdict, event)). The ordinary signed
apex-paper-order-event claim remains mandatory. An order identity is
"review-" + stable_hash(("apex-reviewed-shadow-v1", dossier, verdict)),
binding both objects into the signed journal event. Retain the complete
external evidence and claims; only the review commitment is embedded in the
journal event identifier, not the full signed review.

The reservation helper requires a ready, blocker-free dossier and verdict,
valid report hashes, false authority flags, identical campaign/intent, exact
full quantity and exact journal checkpoint. Review approval and event times
must be chronological and before exclusive expiry. All signatures are checked
against independently pinned trust keys. The helper is an internal composition
function; the CLI is the reconstruction boundary, not arbitrary serialized
dossiers accepted into the helper by untrusted clients.

The existing SQLite append transaction uses BEGIN IMMEDIATE. A guarded
ENTRY RESERVE must match the complete audited state hash and freshly verified
checkpoint. The clock is checked after acquiring the writer lock and again
immediately before commit. Any intervening update, duplicate/replayed event,
clock regression, expiry or failed event invariant rejects the guarded
operation. A failed precommit check rolls back the tentative insert.
The checks do not prove physical commit time or provide a trusted external
clock. Exact retries fail closed; audit the journal before retrying after
uncertain I/O or process interruption.

## CLI

`python -m scorpion.apex_wave24_cli --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --journal JOURNAL --out NEW_RECEIPT`

Input authority SUPERVISED_PAPER_SHADOW_ONLY; fields review (Wave XXIII
input without its authority), review_ms, review_claim, event, event_claim.
Output must be a new private file. An error may leave an empty output; a
failure writing a receipt after commit does NOT imply the reservation was
rolled back. The journal is the authoritative local state. No venue transport
exists; no unattended account or capital authority is granted.

## Compatibility and limits

The compare-and-swap guard is opt-in on the reviewed path. Legacy Wave IX
append remains available for existing shadow journal workflows and is not
globally forced through a review. The journal's existing account reviewer
signature still applies to those operations. Do not treat this optional
path as a repository-wide policy enforcement mechanism. No cross-journal,
cross-process external market snapshot atomicity is claimed; a quote or
provider state may change after review even if local journal does not.

Future work: externally retained decision receipts, authenticated paper
adapter and independently observed fill reconciliation, enforced reviewed
campaign policy with a versioned migration, and end-to-end live data latency
measurements. No real trading readiness is inferred from these tests.
