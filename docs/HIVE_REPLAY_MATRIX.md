# HIVE generated replay matrix

The matrix supplements the fixed 61 assertions with generated, bounded
synthetic lifecycle cases. For each of 64 deterministic seeds, it chooses
16 terminal order facts before synthesizing interleaved receipt histories.
Each per-order causal sequence is preserved while orders are interleaved.
The expected snapshot is constructed from those terminal facts, not derived
from the auditor output.

Eight checks per seed: baseline, exact retry, local receipt gap, missing
snapshot, incorrect snapshot, conflicting event identity, late terminal
event and overfill. Both disposition and reason are compared; successful
cases must also match the snapshot, duplicate count and processed count.
The generated report includes evidence digests and explicit verdicts for
all cases. A regression produces a nonzero exit. Seed, case and evidence
digest can locate a failure for review without an automatic code change.

```sh
PYTHONPATH=src python -m scorpion.hive_replay_matrix
```

The defaults yield 512 scenarios. The programmatic interface is bounded
to 256 seeds and 64 orders per seed. This exercises actual audit logic with
generated fixtures, not a venue emulator or proof of exchange sequencing.
The candidate event row count includes rows in blocked transcripts, not
the count of events successfully processed. Reproducibility is within the
same Python/runtime and source version. The digest is not a signature.

Fastlane runs the matrix and retains the report; full CI also runs its
regression tests. No external connectivity, secrets, private feeds,
market fills, execution or permission-granting behavior occurs.
