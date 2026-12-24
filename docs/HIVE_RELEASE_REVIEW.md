# HIVE offline release-evidence milestone

The review command runs the fixed qualification suite, three complete
replays of the generated matrix, four pinned failure reproductions,
an independent quantity calculation across 1,024 synthetic orders and
two abrupt child-process exit rehearsals against temporary SQLite WAL files.

```sh
PYTHONPATH=src python -m scorpion.hive_release_review
```

The matrix repeats must have identical reports. Every measured run must
finish within five seconds; this deliberately generous absolute ceiling
is not a historical matched-run regression comparison or a live latency SLA.
The failure fixtures preserve previously tested failure modes in source,
not incidents observed in production. The reference sum verifies quantities
on valid histories, not equivalence of complete lifecycle state machines.

The SQLite rehearsals actually exit a child without cleanup, before and after
commit, reopen the database, check row contents and run integrity_check.
This tests an isolated WAL fixture, not the production database, storage
power-loss behavior, broker recovery, signal coverage or network reliability.

The manifest records an optional claimed Git revision, all check outcomes,
measured timings and SHA-256 over the report body. Fastlane supplies the
checked-out PR head as the claimed revision and retains the manifest.
The digest is not a signature or independent attestation; it does not prove
the revision claim. A failed check returns nonzero. READY_FOR_REVIEW is
review-only, not approval to merge, release, deploy or trade. External
readiness remains NOT_TESTED. Existing full CI and operator review remain
necessary.
