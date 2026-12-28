# Scorpion institutional evidence vault

This is a reusable diligence asset for proprietary trading teams and
prospective institutional customers. It makes selected internal engineering
evidence independently verifiable for signature and inclusion without shipping
strategies, order books, account IDs, report filenames, unapproved evidence,
raw market data, or unsalted source hashes.

It is not a performance certificate, proof of data ownership or licensing,
trusted timestamp, proof that reviewers are independent, or paper/live order
authority. A valid proof establishes that the holder of a pinned reviewer key
signed a particular release with the shown claims. Source reports can still
be fabricated by an upstream actor; independent custody and source validation
are separate. A hidden count is always visible. A subset is not completeness,
and counts from different evidence classes are not comparable or additive.

## Evidence classes

- HIVE_SYNTHETIC: fixed HIVE fixture assertions, per-module totals and
  internal evidence/regression digests checked.
- PAPER_RUNTIME_SYNTHETIC: case and stream-schedule totals reconstructed
  from the actual runtime-lab structure and its internal evidence digest.
  The total counts cases and stream schedules, **not** individual assertions.
- HOST_READINESS: fixed read-only provider diagnostic check roster. A failed
  check remains a failed claim. An opening readiness report is neither real
  order execution nor proof of live licensing.

Adding further types requires code review of a fixed projection. Do not accept
freeform descriptions, user names, monetary metrics or trading recommendations
as claim fields. Historical/live performance should have a separate signed
source-recomputed methodology before even considering disclosure.

## Workflow

Install the reviewed package with the paper-evidence extra. Use an isolated
private directory (0700), umask 077 and dedicated non-dispatch identity.
Generate or obtain genuine report JSON; store files privately (0600) and take
independent SHA256 pins. For a synthetic exercise, the existing commands are:

    umask 077
    python -m scorpion.hive_qualification > hive.json
    python -m scorpion paper-runtime-lab --out runtime.json

Do not create a fabricated host report and present it as real. Only admit an
actual host readiness artifact when available. Prepare an owner-only JSON
manifest with this shape; replace every token/pin/path/timestamp with the
actual values and retain it privately. All timestamps are UTC seconds; maximum
release validity is 30 days. An audience is a random 16-byte hex identifier
shared with the intended recipient, not a personal name. Paths are interpreted
relative to the invocation working directory if not absolute.

    {
      "audience": "00000000000000000000000000000000",
      "sequence": 1,
      "previous_release_sha256": null,
      "issued_at": "2026-12-28T17:00:00Z",
      "expires_at": "2026-12-29T17:00:00Z",
      "approved_indices": [0],
      "sources": [
        {"kind":"HIVE_SYNTHETIC","path":"hive.json","sha256":"ACTUAL_DIGEST"},
        {"kind":"PAPER_RUNTIME_SYNTHETIC","path":"runtime.json","sha256":"ACTUAL_DIGEST"}
      ]
    }

Run:

    python -m scorpion.institutional_evidence_vault prepare --manifest manifest.json --out vault.json
    python -m scorpion.institutional_evidence_vault audit --vault vault.json --source hive.json --source runtime.json --out audit.json

The private vault contains salts and source digests; never send it to a
customer. The source audit reopens every exact private source and recomputes
every claim, including withheld claims. The operator must review the entire
vault and audit, verify the source provenance and ownership, explicitly
approve the audience and approved indices, and retain an external audit
record. The auditor signs the exact release payload using Ed25519 under the
domain separation implemented by `signing_bytes(release)`; the release pin
is `stable_hash(release)`. Signing is deliberately not provided by this
worker CLI. Use the separately controlled reviewer signer/key and retain the
64-byte signature as hex in an owner-only signature file. Do not reuse an
order permit signing key.

Use the separately confirmed reviewer public key (32-byte hex), release pin
(32-byte SHA256 hex) and audience (16-byte hex) in the following commands:

    python -m scorpion.institutional_evidence_vault disclose --vault vault.json --signature signature.hex --reviewer-public-key PUBKEY --release-pin PIN --audience AUDIENCE --out capsule.json

Only capsule.json is a candidate for external diligence sharing. Review it
and obtain authorization before sending, especially if any aggregate metrics
are contractually restricted. The sender must communicate pinned reviewer
key, audience and release digest through an independent trusted channel.
The recipient can verify offline:

    python -m scorpion.institutional_evidence_vault verify --package capsule.json --reviewer-public-key PUBKEY --release-pin PIN --audience AUDIENCE --out verification.json

The verifier requires the complete signed approved subset: it rejects omitted,
additional, re-ordered, altered or duplicate proof positions. Random independent
salts conceal unselected commitments against simple dictionary matching;
splitting a release into separately approved subsets requires new signed
releases. The tree has a fixed power-of-two padding rule. Exact duplicate input
files and canonical duplicate JSON are rejected. No raw report contents or
raw file fingerprints are exposed by the capsule.

For subsequent releases retain the previous release payload digest independently,
increment the sequence, and set previous_release_sha256 to that digest. Verify
with --prior-release-pin and --prior-sequence. This validates the referenced
predecessor link, not global append-only consistency or non-equivocation.
A recipient should retain the last accepted pin; do not trust a predecessor
supplied only by the sender. Fresh commitments are not evidence novelty.
Audience binding is not encryption or access control after delivery; recipients
can forward files. Expiry limits continued verification, not copies already
held. This module does not provide revocation, hosting, billing, or tenancy.

## Operational compounding

Retain immutable private report versions, signed release payloads and source
audit results under controlled custody. The result is a recurring, versioned
engineering diligence record: internal evidence remains reusable while each
external disclosure is separately scoped and independently verifiable. Do not
automatically send or sign anything from CI. A future partner distribution
service needs real recipient authentication, revocation and contractual rights
review; it must not have execution or market-data purchase authority.
