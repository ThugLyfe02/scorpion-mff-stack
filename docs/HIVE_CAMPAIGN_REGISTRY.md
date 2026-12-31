# Durable HIVE campaign registry and receipt vault

This registry extends HIVE Campaign Authority with persistent enrollment,
one terminal economic outcome per enrollment, and independently pinned
receipt retention. It is research-only and never dispatches orders.

## Guarantees within one private registry

* SQLite FULL synchronous transactions and BEGIN IMMEDIATE serialize
  concurrent writers. Each mutation requires an independently retained
  expected head, performs a bounded complete chain scan, then appends.
* A campaign identifier, plan digest or account-scoped order commitment
  cannot be re-enrolled. Order commitments include the account pin and
  normalized client order identity; use the same account pin and stable
  identities across all normalization paths.
* Closing requires the original persisted enrollment receipt pin and
  replays the four-role signature verifier and fill truth. The terminal
  result is recorded whether it is a signed declared fill review or an
  economic refusal. Invalid signatures and malformed inputs append
  nothing; missing observations leave a campaign open, never favorable.
* Synthetic and declared paper registries are isolated. Capacity is
  bounded at 256 campaigns, 512 entries and 16,384 order commitments.
  Do not evict older order commitments to bypass uniqueness.
* The registry stores commitments only. It retains no raw callouts,
  order identities, credentials or fills. Local receipt files can be
  published separately using canonical SHA-256 filenames, private
  modes, fsync and atomic no-replace publication. A complete receipt
  audit refuses missing, altered or wrongly bound receipts.

## Operator workflow

Create an owner-only directory (mode 0700) for a new database and a
separate private receipt directory. The scope JSON contains a unique
operator-generated `namespace_sha256` and `data_class` equal to
`SYNTHETIC` or `DECLARED_PAPER`. Retain scope, policy pins and current
head outside the database, under independent operator control.

```sh
export PYTHONPATH=src
python -m scorpion.hive_campaign_registry init \
  --registry /private/registry/campaigns.db --scope /private/scope.json
python -m scorpion.hive_campaign_registry enroll \
  --registry /private/registry/campaigns.db --scope /private/scope.json \
  --head "$INDEPENDENT_HEAD" --policy /private/policy.json \
  --policy-pin "$POLICY_PIN" --plan /private/plan.json \
  --owner /private/owner.json --witness /private/witness.json \
  --as-of-ns "$OPERATOR_NOW_NS"
```

The enroll result returns a new head, full enrollment receipt and its
full-object pin. Persist those independently before continuing. Store
the **nested** `enrollment_record` JSON object, not the outer response,
with the retain command below.

```sh
python -m scorpion.hive_campaign_registry retain \
  --directory /private/receipts --artifact /private/enrollment-record.json \
  --artifact-pin "$ENROLLMENT_RECORD_PIN"
python -m scorpion.hive_campaign_registry close \
  --registry /private/registry/campaigns.db --scope /private/scope.json \
  --head "$INDEPENDENT_HEAD" --policy /private/policy.json \
  --policy-pin "$POLICY_PIN" --plan /private/plan.json \
  --owner /private/owner.json --witness /private/witness.json \
  --enrollment-record /private/enrollment-record.json \
  --native /private/native.json --native-envelope /private/native-signed.json \
  --independent /private/independent.json \
  --independent-envelope /private/independent-signed.json \
  --as-of-ns "$OPERATOR_NOW_NS"
```

A successful close command means a receipt was durably appended,
**not** that the economic review passed. Inspect the nested review
disposition. Retain the nested `review` using its full-object
`review_sha256` from the outer close result, then audit:

```sh
python -m scorpion.hive_campaign_registry retain \
  --directory /private/receipts --artifact /private/closure-review.json \
  --artifact-pin "$CLOSURE_FULL_OBJECT_PIN"
python -m scorpion.hive_campaign_registry audit \
  --registry /private/registry/campaigns.db --scope /private/scope.json \
  --head "$INDEPENDENT_HEAD" --artifacts /private/receipts
```

Receipt auditing checks the entire roster and commitment bindings, not
the original raw observations. Keep original signed inputs securely
for later requalification. Registry and receipt paths must be trusted
private local directories, not shared writable or network filesystems.
The code rejects symlinks and broad permissions at checked paths, but
does not defend against the owner or a privileged attacker.

## Operational limitations and recovery

Do not recover a mismatched head by blindly trusting the database's
latest row. A crash after commit but before the external pin update
requires independent reconciliation and preservation of both records.
Back up the full registry and receipt set using consistent SQLite
backup procedures, verify on restore against the external head, and
retain that head separately. The tool does not provide multi-host
consensus, externally certified time, broker authentication, host
provisioning, global cross-registry deduplication or real-money trading
authority. A production storage operator must supply verified storage,
independent backup and key custody. Full CI rehearses only synthetic
keys and fixture receipts.
