# HIVE campaign recovery

The registry recovery harness preserves the enrolled campaign and closure receipt
chain, even if the original private directory is lost. It does not recover or
independently authenticate the underlying broker/market observations.

## Operator procedure

Use an owner-only directory (0700) for archive, restore and registry paths.
Before backup, obtain the expected registry head and scope from the separately
maintained authority; do not derive these pins from a potentially damaged DB.

```sh
python -m scorpion.hive_campaign_recovery backup \
  --scope scope.json --head "$PINNED_REGISTRY_HEAD" \
  --registry private/registry.db --receipts private/receipts \
  --archive private/registry-backup.zip
```

Retain the printed archive SHA-256 **independently** of the archive and source
machine, together with the expected scope and registry head. Upload the archive
to an independently controlled, encrypted, access-restricted backup location
using an operator-approved process; this module does not upload or encrypt it.

On a separate recovery machine, retrieve those independently retained values and
the archive. Restore to a new directory, never to the active registry:

```sh
python -m scorpion.hive_campaign_recovery restore \
  --scope scope.json --head "$PINNED_REGISTRY_HEAD" \
  --archive private/registry-backup.zip --archive-pin "$PINNED_ARCHIVE_SHA256" \
  --destination private/restored
```

A successful restore produces `restore-receipt.json` only after SQLite integrity,
registry head, scope, complete receipt roster and artifact checks pass. Treat any
directory without a success receipt as incomplete (including after process or
machine termination); do not activate it. An independently controlled raw
evidence replay and authority requalification remain mandatory before resuming
any supervised paper campaign. Neither backup nor restore grants order authority.

## Limits and CI

The stored-only archive is bounded to 64 MiB, DB to 32 MiB, manifest to 128 KiB,
with exact member names, independent hash pins and no overwrite. The source
database is snapshotted via SQLite backup rather than direct file copy.
Availability under concurrent write pressure is not guaranteed; the operator
should retry with a fresh independently pinned head. The harness assumes an
owner-private POSIX filesystem and trusted local execution environment, not a
hostile root user. It is neither the independent archive vault nor a raw market
data backup. CI exercises a synthetic source-loss recovery and adversarial
archive cases; its receipt is not production evidence.
