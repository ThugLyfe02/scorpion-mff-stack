# Independently operated continuity witness

The original evidence lake's local hash chain is verifiable relative to a
retained anchor. This extension makes it possible for an independently controlled
operator to maintain that anchor and sign its receipt using a separate Ed25519
key. Neither Scorpion nor its research agents can sign for the witness unless
the operator gives them that key, which must not happen.

The witness attests **receipt of a contiguous chain of commitments**. It does
not certify event truth, source clock accuracy, market coverage, realized
profit, or RFC 3161/external trusted timestamping. Its reception time is
the witness host's local clock. Initial bootstrap attests receipt now, not the
earlier event ingestion date. Hash commitments and precise ingestion timestamps
may reveal activity patterns; protect the transport and review data rights.

## Protocol

* Distinct pinned producer and witness public keys, stream identity, and
  domain-separated signed REQUEST/RECEIPT envelopes.
* Start at genesis. A bounded suffix contains only sequence, event ID hash,
  original ingested timestamp, previous hash and record hash. The producer
  verifies local event content and the witness recomputes each chain commitment.
  No symbols, prices, raw messages or trade decisions are exported.
* The witness requires the next contiguous sequence and exact previous signed
  receipt identity. No forks, skipped ranges, clock regression in the witness
  receipt chain or competing claims for the same anchor.
* Separate append-only SQLite journals commit exact signed requests and
  receipts. The witness commits before publishing an immutable receipt file.
  Replays return the original receipt, including after crash/restart. The
  producer validates receipts against the exact original request before moving
  its local retained anchor. No mutable ACK or externally trusted timestamp.
* Both roles can independently replay their journal and verify signatures,
  receipt linkage and source-header continuity. An independently retained
  receipt ID detects truncation; without one, a privileged journal administrator
  could erase its entire history. No key rotation in-place: provision a new
  explicitly approved stream and retain the old public key/journal.

The receipt backlog is bounded per poll (up to 10,000 proof headers); status
includes unwitnessed record count. It does not silently skip high-rate market
data. Measure sustained throughput and storage on the actual entitled workload
before setting capacity limits. Retain the original approved request/receipt
files for restart recovery; archive with operator-controlled retention.

## Operator provisioning (not activated by this commit)

Install `.[witness]` on each host, or the existing verified dev installation.
Use **a separate independently controlled witness host/account**; the supplied
service templates are deliberately separate. No paid host is provisioned or
external connection made by this repository.

On the producer's securely provisioned host:

```sh
scorpion-evidence-witness create-key --private /etc/scorpion-witness/producer.key
scorpion-evidence-witness public-key --private /etc/scorpion-witness/producer.key \
  --destination /etc/scorpion-witness/producer.pub
```

On the independently controlled witness host, create and export its separate
witness.key/witness.pub the same way. Exchange only public keys and verify
fingerprints independently. Private files are owner-only, cannot be symlinks,
and cannot be overwritten by the key generator. Never send private keys or
seed material through chat, source control, environment dumps or the shared
spool. The public key export is separate so an interrupted generation does not
require replacing a valid private key.

Configure the protected transport folder on both hosts using an authorized
file transport (for example an operator-managed sync or shared filesystem).
The services do not establish that transport. Pin the same stream and public
keys; provision journal directories and service identities. Each role's local
private key and database must be outside the transport folder and accessible
only to its owner. The service templates run with no network or brokerage
access. Enable producer and witness after the operator has verified the
transport and isolation. Retain logs and monitor unwitnessed-record lag.

```sh
scorpion-evidence-witness verify-journal --journal /var/lib/scorpion-witness/receipts.sqlite \
  --stream scorpion-research-v1 --producer-public /etc/scorpion-witness/producer.pub \
  --witness-public /etc/scorpion-witness/witness.pub --retained-receipt "$RECEIPT_ID"
```

A third party with the pinned witness public key may verify a receipt against
a local restored evidence lake with `verify-receipt` and the original receipt
file. The receipt binds the exact anchor, not any unwitnessed suffix. The
optional daily witness-room service publishes signed-receipt-backed diligence
reports; it refuses to publish a witnessed claim before a nonempty receipt
exists. The report clearly distinguishes its unwitnessed suffix and marks
whether the producer ingestion clock exceeded the witness reception clock.

The original local evidence room remains available even if the witness is
unreachable. It does not masquerade as independent attestation. Operator
activation, independent trust/key custody and verified file transport remain
real-world dependencies, not synthetic tests.
