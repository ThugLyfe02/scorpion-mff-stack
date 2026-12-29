# Independent HIVE performance and reliability evidence

Two review-only components complement the matched benchmark and existing
institutional research journals. Neither has a connection to Discord, a
broker, a deployment API or an autonomous execution pathway.

## Performance evidence

`hive_benchmark_review` checks the complete benchmark schema, frozen
baseline/workload, candidate revision, fixed AB/BA schedule, sample bounds
and checksum. It independently recomputes all derived numbers without
calling the producer's summary function. A rehashed but inconsistent report
is rejected. An optional expected report hash from a separately retained
trusted index checks artifact identity, not measurement authenticity.

```sh
PYTHONPATH=src python -m scorpion.hive_benchmark_review \
  --report hive-matched-benchmark.json --revision "$(git rev-parse HEAD)"
```

A successful report establishes internal numerical consistency. It does
not prove the runner, revisions, environment or externally declared raw
samples are truthful. Keep artifact origin and benchmark protocol pinned
outside the report; do not compare timing across different runner types
or measurement implementations without a new matched experiment.

## Fixed-schedule reliability evidence

The pure `hive_reliability_review.review` interface takes a declared
cadence plan, immutable slot-keyed observations, and a closing time.
Duplicate slots, reused evidence labels, out-of-window observations,
premature finalization and invalid counters are rejected. Missing and
explicit UNKNOWN observations count as unknown, not healthy. Output
includes the exact lower and upper healthy-slot fractions and longest
unhealthy-or-unknown slot run, not inferred continuous service uptime.
A complete observation roster can meet a declared threshold; an incomplete
roster cannot pass, even when its conservative lower bound meets the target.

The plan must be frozen and the observations collected independently by
an authorized operator; the pure function cannot prove these external
facts. Evidence labels are declared hashes, not independently verified
source signatures. For reconstruction, retain the original plan and
roster privately outside Git. No source messages are required. The CLI
generates only a fixed synthetic fixture for CI; it never observes a host.

HIVE Fastlane archives both reports. The next operational step requires
a dedicated approved worker and independently timed service-health
observations; these synthetic results are not external readiness.
