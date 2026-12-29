# Encrypted institutional epoch backup and recovery

The portable epoch archive now has an optional encrypted transport envelope.
This is a private, offline research-only codec, not a remote backup service.
It never submits orders, transfers files, provisions keys, prunes data, or
verifies market-data licensing. Retain the independent witness seal and the
ciphertext digest outside the capture host.

## Format and security boundary

- A fixed versioned header contains a fresh 256-bit random salt and the
  independently pinned epoch seal digest. It does not contain the encryption
  key, symbols, record counts, filing data, or policy metadata.
- HKDF-SHA256 derives a unique AES-256-GCM key from an externally generated
  32-byte random master secret and the salt, with domain-separated context.
  Each frame uses its monotonically increasing ordinal as a 96-bit nonce.
  The complete header, ordinal, and plaintext frame length are authenticated.
- The 1 MiB frame limit and original archive byte bounds are enforced before
  decryption. All non-final data frames must be full length except the last.
  An authenticated zero-length terminal frame and exact EOF are mandatory.
  This rejects truncation, reordering, duplication, appending, and corruption.
- Verification also checks the external SHA-256 ciphertext pin, original
  Ed25519 witness signature, independently retained seal pin, original
  signed evidence, and reconstructed admission digest. Encryption does not
  establish independent identity or source authenticity.
- A candidate encrypted file is fully replayed before no-clobber publication.
  Decryption streams authenticated chunks into the existing archive parser.
  Verification does not materialize a plaintext archive. Restore creates an
  owner-only temporary SQLite database and publishes only on complete replay
  including the terminal tag and external ciphertext digest.
- This format leaks ciphertext length and the seal digest. A local privileged
  administrator, compromised Python process, untrusted kernel or stolen key
  can defeat confidentiality. Python does not promise secure memory zeroing.
  A killed restore process may leave a private plaintext temporary database.
  Use encrypted storage and an approved cleanup/recovery procedure.

## Operator deployment checklist

1. Obtain licensing/retention approval for both primary and off-host copies.
2. Provision an approved secrets manager/KMS-managed secret with 32 bytes of
   cryptographically random key material. Mount the raw bytes as a regular,
   owner-only, single-link file in an owner-only directory on the approved
   backup or recovery host. Do not use a password, an API key, a signing key,
   source control, a manifest value, command-line text, or the archive itself
   as the master secret. Keep it separate from the ciphertext and witness.
3. Export an independently sealed epoch using the existing epoch CLI. On a
   trusted host, build a pinned private encryption manifest (below); retain
   the returned ciphertext digest and seal pin in a separate trusted catalog.
   Treat report paths as sensitive. Move only ciphertext off-host, using
   approved storage and credentials; this program never uploads it.
4. Copy the ciphertext to a distinct approved recovery host and independently
   pin the digest, witness public key, and seal. Verify with a read-only
   recovery operator and then restore into a new encrypted-volume directory.
   Compare the restored admission digest with the original witness archive.
5. Keep backup keys under an independent key lifecycle with recovery and
   rotation drills. For rotation, re-encrypt from verified source with the
   new key and retain a new digest. Never retire keys until all required
   versions have verified recoverability. Operator approval is required for
   any cleanup; the codec has no retention or deletion authority.

## Operator interface

Use the existing manifest-pinned CLI:

```sh
python -m scorpion.institutional_epoch_cli --manifest PRIVATE_MANIFEST \
  --manifest-sha256 EXTERNAL_MANIFEST_SHA256 --as-of-ns AS_OF_NS --out PRIVATE_REPORT
```

All three manifest schemas require `authority: RESEARCH_ONLY`, `archive`
(input path), `key_file` (path only), `expected_seal`, and `witness_key`.

| Schema | Additional fields |
|---|---|
| scorpion.capture-epoch-encrypt-input.v1 | destination |
| scorpion.capture-epoch-encrypted-verify-input.v1 | expected_backup |
| scorpion.capture-epoch-encrypted-restore-input.v1 | expected_backup, destination |

Encryption returns a report containing the ciphertext digest and exact epoch
verification. Verification and restore return the same report on the same
artifact. The public console only emits status and a report commitment.
A successful report is local cryptographic evidence, not a remote recovery SLA.

## Local verification

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_encrypted_backup.py -v
```

The tests use synthetic signed capture fixtures. They exercise identical
reconstructed admission reports, independent seal and witness requirements,
fresh salts, wrong keys and pins, multi-frame reordering and duplication,
truncation and terminal tag failures, bounded frames, no-clobber publication,
private key permissions, link rejection and manifest integration. No
market data or broker access is involved.
