# Independent paper checkpoint custody

This implementation extends PR #17 without changing its original offline v1 commands. It is a custody protocol and an offline
recovery aid. It never resumes a worker, clears a latch, releases an uncertain
reservation, signs economic outcomes, or grants order authority.

## What the witness proves

The execution host exports the exact event suffix after its last independently
retained receipt. The witness verifies every SHA-256 link, the initialization
policy, the fixed account/session scope, and the expected previous receipt.
It persists the request and an Ed25519-signed receipt in one SQLite transaction
before replying. The v2 witness requires private regular files, DELETE journal
mode and verified `synchronous=EXTRA`; an unexpected WAL database is refused.
The EXTRA setting synchronizes rollback-journal deletion before acknowledgement.
An exact retry of the latest request returns the same receipt;
a competing fork, old parent, changed sequence or invalid proof refuses.

The receipt signature proves that the pinned witness key accepted that history.
It does not prove that the operator separated custody or that the broker filled
an order. Reports therefore retain `custody_independence_verified=false`,
`authorizes_orders=false`, and `resume_authorized=false`. Independently retain
the latest receipt hash; an older valid signature is not proof of the latest
state. If both the witness database and all externally retained receipt pins
are rolled back, this single-witness protocol cannot detect that rollback.

Run the witness under a separate operator on another host. The execution host
gets a client TLS identity and the witness public key, never the witness signing
key. The service supports one pinned account/session per database. Custodian
backup, retention, key protection, certificate renewal, access review and
deployment are operational responsibilities; none is asserted by unit tests.

## Protocol compatibility

PR #17's `paper-checkpoint-export`, `paper-checkpoint-accept` and
`paper-checkpoint-verify` keep their v1 envelopes and APIs. V1 now rechecks every
retained receipt, including older signatures and receipt-parent links, before
accepting an extension or returning an exact retry.

The stronger transport uses `paper-custody-*`, request/receipt schema **v2**, a
separate signature domain and `/v2/paper-checkpoints`. Its trust declaration is
`scorpion.paper-checkpoint-trust.v1`, which did not exist in the older protocol.
Initialize a new v2 witness explicitly; neither protocol silently migrates,
reinterprets or imports the other's database or signed receipts.

## Pin trust before the session

Create and independently retain the SHA-256 of this declaration. All values
below are placeholders; do not commit account information or private keys.

```json
{
  "schema": "scorpion.paper-checkpoint-trust.v1",
  "authority": "CHECKPOINT_ONLY",
  "account_ref": "PAPER_ACCOUNT_UUID",
  "session_date": "2026-12-03",
  "risk_sha256": "SEMANTIC_POLICY_DIGEST_RETURNED_BY_LEDGER",
  "witness_id": "INDEPENDENT_CUSTODIAN_ID",
  "witness_public_key_hex": "64_LOWERCASE_HEX_CHARACTERS",
  "client_certificate_sha256": "SHA256_OF_CLIENT_CERTIFICATE_DER",
  "endpoint": "https://YOUR_CUSTODY_HOST:8443/v2/paper-checkpoints",
  "registered_ts_utc": "2026-12-02T22:00:00+00:00",
  "expires_ts_utc": "2026-12-04T00:00:00+00:00"
}
```

`risk_sha256` is the ledger's canonical `PaperRiskPolicy.digest`, whereas CLI
`--policy-sha256` is the hash of the exact risk JSON file. They serve different
purposes and must not be interchanged. Trust must predate the regular session
open and expire no later than seven days after its close. The witness signing
key file contains exactly 32 raw Ed25519 private-key bytes, created and held by
the custodian with mode 0600. Symlinks and group/world-readable signing or TLS
private keys are refused. Its public key must match the pinned declaration.

## Initialize and serve on the custody host

```sh
python -m scorpion paper-custody-witness-init \
  --checkpoint-trust /private/checkpoint-trust.json --checkpoint-trust-sha256 TRUST_PIN \
  --witness-db /private/witness-session.db

python -m scorpion paper-custody-witness-serve \
  --checkpoint-trust /private/checkpoint-trust.json --checkpoint-trust-sha256 TRUST_PIN \
  --witness-db /private/witness-session.db --witness-signing-key /private/witness.key \
  --certificate /private/server.pem --tls-private-key /private/server.key \
  --client-ca /private/client-ca.pem --host YOUR_BIND_ADDRESS --port 8443 \
  --authorize-witness-service
```

Initialization is exclusive; a missing database is never silently recreated by
the service. TLS requires a trusted client certificate **and** its exact pinned
DER fingerprint. The sender verifies the server certificate and hostname. No
redirect or ambient proxy is used. Compressed requests/responses are refused,
the request and reply have byte bounds, and upload has an overall five-second
deadline. The witness allows four concurrent handlers with bounded bodies;
the database serializes acceptance. Startup does not start any trading process.

## Export and upload on the execution host

The first export anchors the complete opening ledger. Later exports require the
previous signed receipt and its independently retained hash, and include only
new ledger events. A fully verified ledger and its suffix are read in one
read-only transaction.

```sh
python -m scorpion paper-custody-prepare \
  --ledger /private/paper.db --policy /private/risk.json --policy-sha256 RISK_FILE_PIN \
  --checkpoint-trust /private/checkpoint-trust.json --checkpoint-trust-sha256 TRUST_PIN \
  --out /private/checkpoint-request.json

python -m scorpion paper-custody-upload \
  --checkpoint-trust /private/checkpoint-trust.json --checkpoint-trust-sha256 TRUST_PIN \
  --request /private/checkpoint-request.json --request-sha256 REQUEST_PIN \
  --ca /private/server-ca.pem --client-certificate /private/client.pem \
  --client-key /private/client.key --out /private/checkpoint-receipt.json \
  --authorize-checkpoint-upload
```

For each subsequent prepare command add `--previous-receipt` and
`--previous-receipt-sha256`. Use new output filenames: private atomic publication
never overwrites existing files or symlinks. Upload within five minutes of
capture. On an uncertain response, retain and retry the exact request bytes;
do not manufacture a new parent or accept a receipt from a different request.
If the witness has already advanced, reconcile the independently retained
receipt history with its operator. No automatic background uploads are enabled.

An air-gapped custodian can use `paper-custody-witness-accept` with the same
trust/database/signing key, `--request`, `--request-sha256`, and `--out`. Move the
request by an independently controlled process; a local test witness provides
protocol coverage but is not independent custody.

## Recovery and consistent backup

```sh
python -m scorpion paper-ledger-backup \
  --ledger /private/paper.db --policy /private/risk.json --policy-sha256 RISK_FILE_PIN \
  --ledger-head EXPECTED_CURRENT_HEAD --out /private/forensic-copy.db

python -m scorpion paper-recovery-witness-audit \
  --ledger /private/forensic-copy.db --policy /private/risk.json --policy-sha256 RISK_FILE_PIN \
  --checkpoint-trust /private/checkpoint-trust.json --checkpoint-trust-sha256 TRUST_PIN \
  --receipt /private/checkpoint-receipt.json --receipt-sha256 INDEPENDENT_RECEIPT_PIN
```

Backup uses SQLite's backup API, verifies database integrity and the requested
ledger head, then atomically publishes the complete private copy. It preserves
committed WAL state; it never treats a loose copy of the main database file as
a complete backup. A head mismatch refuses publication. The 64 MiB resource
bound accounts for the actual SQLite page size, including 64 KiB pages.

The recovery audit verifies the witness signature and scope, then delegates to
the existing complete ledger-chain audit. Optional `--source-artifact` and
`--source-sha256` add the separately collected venue observation. A valid suffix
after the receipt remains unanchored. An absent external order remains unknown.
The report can never authorize resumption or automatic resubmission.

## Runtime storage gate

`paper-storage-check` reports whether the linked SQLite version contains a
documented WAL-reset fix. Worker startup, real-transport paper venue
construction, and network order CLI commands fail closed on unrecognized builds.
Offline diagnostics and explicitly injected synthetic transports remain usable.
Recognized series are 3.53.0 and later, 3.51.3 and later patches in 3.51, and
the documented 3.44.6 / 3.50.7 backport branches and later patches within those
branches. The withdrawn 3.52 series is conservatively refused. A vendor backport with an older
version string requires a separately reviewed implementation change, not an
operator bypass flag. Version acceptance is not disk/fsync or latency certification.

## Primary references

- [SQLite rollback-journal durability and synchronous EXTRA](https://www.sqlite.org/pragma.html#pragma_synchronous).
- [SQLite withdrawn 3.52 release](https://www.sqlite.org/news.html).
- [SQLite WAL, WAL-reset defect and published fixes](https://www.sqlite.org/wal.html).
- [Python SQLite consistent backup API](https://docs.python.org/3.13/library/sqlite3.html#sqlite3.Connection.backup).
- [Python TLS peer verification](https://docs.python.org/3.13/library/ssl.html#ssl.SSLContext.verify_mode).
- [Ed25519 signing and verification](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/).

Verification uses synthetic ledger state, tamper/fork/rollback faults, actual
loopback mutual TLS, refused client identities and complete SQLite backups.
It does not contact a broker, upload to a real custodian, deploy a service,
establish independent custody, or certify a trading result.
