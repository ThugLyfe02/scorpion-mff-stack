# Prospective HIVE campaign authority

This is a research-only verifier over the frozen-roster fill truth layer.
A policy pins the campaign, account fingerprint, declared data class,
validity interval and four distinct Ed25519 public keys:

* OWNER signs the frozen plan.
* ENROLLMENT_WITNESS signs that owner's envelope and the plan.
* NATIVE and INDEPENDENT sign their separate normalized observation
  digests, both bound to the same campaign, plan and enrollment.

Signatures are domain-separated by protocol and role, and cover canonical
JSON. The plan owner signature, witnessed enrollment and online enrollment
review must be declared before the first decision. The closing review
reproduces the prospective receipt and requires independently retained
pins of the policy, witness envelope and prospective receipt. Observation
signatures must be within the declared observation window, after their
observed timestamps and not in the future relative to the review clock.
The underlying fill-truth economic and complete-roster tests are still
mandatory. Signed zero-fill or invalid observations are not admitted.

## Operator workflow

The signing API consists solely of the public payload constructors
`owner_payload`, `enrollment_payload`, `observation_payload` and
`signing_bytes`. Keep private keys in separate, operator-controlled
signing environments; the verifier never creates or stores private keys.
Do not use the public deterministic test keys for real campaigns.

Before the first decision, run the following in a controlled environment
with an independently supplied current epoch-nanosecond clock:

```sh
PYTHONPATH=src python -m scorpion.hive_campaign_authority enroll-review \
  --policy /private/policy.json --policy-pin "$POLICY_PIN" \
  --plan /private/plan.json --owner /private/owner.json \
  --witness /private/witness.json --as-of-ns "$OPERATOR_NOW_NS" \
  > /private/enrollment-review.json
```

Retain the policy, witness-envelope and full enrollment-review object
pins prospectively, separately from the evidence producer. For this
protocol, pins are SHA-256 of canonical JSON, including all fields of the
object. The receipt's internal `review_sha256` hashes its body only; its
external full-object pin is a different digest. Protect against replacing
or forking the campaign enrollment in the independent record store.
The CLI is stateless and does not enforce uniqueness across invocations.

After close, verify the signed observations using:

```sh
PYTHONPATH=src python -m scorpion.hive_campaign_authority qualify \
  --policy /private/policy.json --policy-pin "$POLICY_PIN" \
  --plan /private/plan.json --owner /private/owner.json \
  --witness /private/witness.json --enrollment-pin "$WITNESS_PIN" \
  --enrollment-record /private/enrollment-review.json \
  --enrollment-record-pin "$RECEIPT_PIN" \
  --native /private/native.json --native-envelope /private/native-signed.json \
  --independent /private/independent.json \
  --independent-envelope /private/independent-signed.json \
  --as-of-ns "$OPERATOR_NOW_NS"
```

Envelopes are JSON objects with exactly `payload` and lowercase hex
`signature`. Raw observations follow HIVE fill truth. Run on private
data only; the CI fixture uses no account data or production keys.

## Boundary

Configured-key verification is not broker authentication. Distinct public
keys do not prove different human custody or independently collected data.
Caller-provided clocks and pins do not prove externally trusted timestamps,
prospective retention, or global uniqueness. Paper credentials, broker
account identity and actual native telemetry require separate qualification.
No training, model promotion, order dispatch, deployment or real-money
authority follows from this review. The new synthetic fixture report is
retained by full CI, separate from the v2 release capsule.
