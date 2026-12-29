# Private sealed institutional capture epochs

The existing bounded capture journal is designed for short policy epochs,
not permanent high-volume storage. This module creates a portable deterministic
archive of the original reviewed envelope bytes, independent of SQLite page
layout, and restores a new journal only after complete cryptographic replay.

No market-data redistribution, order authority, source authentication or
deletion authority. Local base archives are owner-only and plaintext. The optional
[authenticated encrypted backup codec](INSTITUTIONAL_ENCRYPTED_BACKUP.md)
can protect off-host copies; key provisioning, transport and storage still
require an approved external system.

## Trust and rollover

1. Choose bounded, non-overlapping policy epochs; provision each new
   capture journal separately. End the old policy's declared interval before
   sealing (the code refuses premature seals). Capacity exhaustion before
   expiry is still a supervisor escalation. The seal does not physically
   disable other legacy writer processes or prove clocks are trustworthy.
2. Once an epoch has elapsed, the independent checkpoint witness uses its
   verified copy and externally retained final checkpoint to preview the
   seal payload. The payload binds policy, exact capture head and admission
   digest, segment and record counts, sealed clock, and predecessor seal.
3. Sign exactly `institutional_capture_epoch.signing_bytes(payload)`
   with the separate witness key. Retain the canonical envelope
   `{"payload": ..., "signature": "..."}` and its SHA-256 commitment
   (the canonical `stable_hash`) externally. Never place the signing key
   on the capture worker. Genesis predecessor is 64 zeroes. Each later
   epoch links the previous externally retained seal digest.
4. Export the worker archive against the pinned independent seal and public
   key. The source snapshot is fully replayed in the same SQLite transaction
   before streaming the canonical bytes. Format: one canonical JSON header
   (policy and signed seal), then one canonical JSON line per original
   signed capture segment. No compression, tar extraction, code
   deserialization, remote transfers, or third-party dependencies.
5. Independently verify the exported file; restore a new private journal on
   a separate approved host during a recovery drill. Restoration is
   no-clobber, uses a private temporary database, checks every signature,
   replay invariant, final count and digest, and verifies the reconstructed
   database before atomic publication. An incomplete or corrupt archive
   never publishes a partial database. No automatic pruning follows export
   or restore. Keep original records until independent retention approval.
6. Audit the full bounded epoch chain against the independently pinned
   expected tip and witness key. The same dataset, stream, instrument and
   data class are required across epochs. Overlapping policy intervals,
   altered predecessors, and omitted final epochs are rejected.
   Gaps and empty epochs are reported, not interpreted as complete coverage.
   The maximum chain roster is 16 epochs; larger archives require a future
   externally anchored catalog, not silently truncating a chain.

The archive signature establishes control of a pinned witness key, not
organizational independence, vendor authenticity, independent time,
entitlement, uptime, or empirical trading performance. A signed epoch is a
declared checkpoint, not an attestation that no other possible records
exist. Market-data rights govern export and storage even for private copies.

## Operator interface

Use `python -m scorpion.institutional_epoch_cli --manifest PATH
--manifest-sha256 HEX --as-of-ns NS --out PRIVATE_REPORT_PATH`.
Manifest bytes must be private canonical JSON. All operations use
`authority: RESEARCH_ONLY` and exact schema-specific keys:

| Schema | Other fields |
|---|---|
| scorpion.capture-epoch-preview-input.v1 | journal, policy, policy_pin, expected_head, predecessor_seal_sha256 |
| scorpion.capture-epoch-export-input.v1 | journal, destination, policy, seal, witness_key, expected_seal |
| scorpion.capture-epoch-verify-input.v1 | archive, witness_key, expected_seal |
| scorpion.capture-epoch-restore-input.v1 | archive, destination, witness_key, expected_seal |
| scorpion.capture-epoch-chain-input.v1 | archives (ordered archive/expected_seal objects), witness_key, expected_tip |

The CLI publishes a separate private report without replacement and emits
only status and a report commitment. If publication fails after a complete
archive or journal is visible, independently reverify it against the retained
seal; never overwrite an existing artifact. Local ownership and mode checks
are not protection against an administrator with unrestricted filesystem access.

## Verified synthetic smoke cases

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_capture_epoch.py -v
```

The tests exercise the real signed capture and checkpoint stack, portable
archive roundtrip, independent signature and pin failures, corrupt/truncated
records, trailing bytes, no-clobber filesystem controls, policy substitution,
gap and empty epoch preservation, overlap and predecessor rejection, and CLI
integration. No actual market feed or broker order is involved.
