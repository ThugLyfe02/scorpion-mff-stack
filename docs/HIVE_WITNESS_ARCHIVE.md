# Crash-consistent synthetic failure memory

The archive is an offline, private SQLite store for the bounded cross-order
model checker. It contains only frozen synthetic cases and opaque hashes.
It never retains supplied historical actual-result bodies, source messages,
broker data or credentials. Report and revision pins are declarations;
archive admission proves membership in the model domain, not historical
failure authenticity or a trusted acquisition time.

## Operator workflow

Use an owner-only directory and keep the returned head independently of
the database (for example in an approved separately controlled evidence
index). Do not commit the private DB or credentials to Git.

```sh
mkdir -m 700 private-regressions
PYTHONPATH=src python -m scorpion.hive_witness_archive init private-regressions/witness.db
PYTHONPATH=src python -m scorpion.hive_witness_archive append private-regressions/witness.db \
  --head "$PREVIOUS_HEAD" --witness witness.json \
  --revision "$DECLARED_REVISION" --report-pin "$DECLARED_REPORT_SHA256"
PYTHONPATH=src python -m scorpion.hive_witness_archive qualify private-regressions/witness.db \
  --head "$INDEPENDENTLY_RETAINED_HEAD"
```

Each append serializes with BEGIN IMMEDIATE, compares the external head,
validates the existing hash chain, and writes the new entry transactionally
with synchronous FULL. Repeated identical declarations at the current head
are idempotent, conflicts and stale heads are refused. The archive caps
entries at 256; the caller must arrange a separately reviewed rotation
rather than silently evicting older cases. Qualification checks each case
against the current frozen domain in one enumeration and reruns the audit;
a reproduced failure produces a nonzero CLI exit. An empty archive is
not evidence of absence of defects.

Crash tests terminate a child immediately after the actual INSERT (before
commit), and again after append returns (after commit). They assert exact
head/record recovery and SQLite integrity. These are process-crash tests,
not power-loss, disk-controller, or distributed filesystem certification.
If a crash occurs after commit but before the external head is recorded,
the old pin fails closed: investigate and reconcile the independently
retained evidence, never automatically re-anchor an untrusted DB.
The private directory is assumed controlled by the operator; this is not
a hostile local writer or independently signed history defense.

The Fastlane synthetic command creates a temporary archive for a deliberately
mutated fixture, reproduces its current review, and deletes the temporary
DB. The CI artifact is retained for 30 days; the operator can maintain the
actual private archive beyond that period. No actual incident, live service
deployment, broker execution or trading authorization is claimed.
