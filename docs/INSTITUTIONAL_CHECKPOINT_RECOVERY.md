# Independently authorized capture transitions

This opt-in offline worker expands the existing private capture admission
pipeline. It does not subscribe to data, claim an exchange license, route
orders, or possess a signing key. The supervisor still owns external trust.

## Three roles and two copies

Producer signs normalized event batches; reviewer signs the independently
reviewed envelope; a separate witness key signs an exact proposed transition.
Pin the witness public key independently in the worker credential store.
The witness must maintain its own independently checkpointed journal and
immutable reviewed spool copy. The worker cannot sign any authorization.

1. On the witness copy, use the existing compounding CLI with a byte-pinned
   `scorpion.capture-checkpoint-preview-input.v1` manifest. Fields are
   `schema`, `authority: RESEARCH_ONLY`, the normal capture source manifest
   `capture` (including the independently retained external head),
   `spool`, `segments` (1–64), and `expires_ns`. The explicit CLI as-of
   clock is the authorization issuance time. All requested segments must
   exist and validate; preview never edits the journal or signs anything.
2. Independently check source, review, and license claims. Sign exactly
   the preview's authorization_payload using
   `institutional_capture_checkpoint.signing_bytes(payload)` with the
   witness's offline key. Retain the signed authorization externally,
   then hand over a canonical JSON object containing payload and signature
   (Ed25519 signature as lowercase hex). Do not transfer the private key.
3. Install the existing capture policy and policy-pin plus witness-key
   (public key hex) and authorization credentials under the supervisor's
   protected configuration. Do not place these in source control.
4. Disable the original capture timer and enable the new checkpoint timer
   only after explicit operator approval. Both services share the existing
   private state directory and must not be used concurrently.
5. The worker checks policy, independent key separation, signature,
   issuance/expiry, exact starting sequence and head, and every requested
   segment. It commits the whole authorized prefix or rolls it all back.
   Extra spool segments cannot enter the transaction. A previously committed
   exact target produces the same receipt even after authorization expires;
   a new write after expiry is refused. Any other local state refuses.
6. The deterministic private receipt name is the authorization envelope
   digest. Publication is atomic and does not replace an existing artifact.
   Identical receipts are verified and fsynced; conflicting files and symlinks
   refuse. If the process dies after database commit but before publication,
   run the same signed authorization again, not a new locally inferred head.
7. The witness independently verifies the target against its retained
   authorization, advances its own verified copy, retains the resulting
   externally acknowledged head, and only then issues the next authorization.
   A worker receipt is not a signature from a trusted external witness and
   must never itself become the source of authority.

No automatic pruning: retain spool and receipts until independently reviewed
retention policy is applied. Use bounded capture epochs. An expired
authorization or checkpoint conflict requires supervisor intervention;
no local trust-on-restart, automatically regenerated permit, or source
authentication claim. Signatures prove key control, not trusted time,
vendor origin, actual latency, or regulatory entitlement.

The new timer is an opt-in deployment template only. Real continuity also
requires an authorized licensed adapter, independent review/witness process,
out-of-band delivery and durable external checkpoint retention. No daemon
or host was provisioned by these changes.

## Smoke checks

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_capture_checkpoint.py -v
```

Synthetic separate witness/worker journals exercise exact-prefix admission,
recovery after publication loss and expiry, malformed witness signatures,
key separation, missing segments, forged targets, stale authorization,
receipt conflicts, symlink rejection, and prospective review-clock checks.
