# HIVE release evidence continuity

A capsule packages the exact 13 synthetic release evidence reports and
the v2 index, using canonical JSON. It excludes unrelated files, private
regression archives and operational credentials. The packaging step
checks the exact roster, index digest, per-report digests and authority
boundary; it is not a source authentication or a semantic replay.
The replay command regenerates the complete index with the current
checkout's reviewer and compares all canonical fields.

Fastlane now seals and replays a fresh capsule, rehearses a one-entry
history and preserves the capsule, replay receipt, chain and audit.
Its pins are computed inside CI, not independently attested. CI
artifacts expire after 30 days: an operator must retain copies and
pins elsewhere if they are needed long term.

## Independent retention

Keep the capsule filename as its canonical JSON SHA-256 plus `.json`.
Keep an independently retained copy of the latest history head,
capsule pin and release revision, outside the store. Verify against a
trusted checkout of the corresponding revision before appending.
The history output is immutable by convention: create a new version
rather than overwrite the prior file, serialize concurrent writers,
and update the independently retained head only after backup and audit.
For example:

```sh
export PYTHONPATH=src
python -m scorpion.hive_release_capsule verify \
  --capsule /private/release.json --capsule-pin "$INDEPENDENT_CAPSULE_PIN"
python -m scorpion.hive_release_capsule empty > history-genesis.json
python -m scorpion.hive_release_capsule append \
  --history history-genesis.json --head "$GENESIS_PIN" \
  --capsule /private/release.json --capsule-pin "$INDEPENDENT_CAPSULE_PIN" \
  > history-next.json
python -m scorpion.hive_release_capsule audit \
  --history history-next.json --head "$INDEPENDENT_NEW_HEAD" \
  --directory /private/content-addressed-capsules
```

The genesis pin is 64 zero characters. The next head is the
`head` field of the new history. Audit refuses missing blobs, duplicate
capsules, reordered or truncated chains, bad pins and inconsistent
revision/index metadata. The first schema supports 256 entries and
8 MiB canonical capsules; there is no automatic eviction.
For a future schema migration, preserve the old chain and reviewer.

The audit deliberately reports only integrity and declared benchmark
dispositions, not cross-host speedup, investment returns, chronological
authenticity, historical failure truth, or readiness. It verifies no
broker credentials, source revision signatures, private archive or
Discord authorization. The CLI is offline and never grants orders,
deployment, or model promotion. No always-on service is provisioned.
