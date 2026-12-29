# HIVE matched-revision performance evidence

This review lane compares the candidate against immutable commit
`b6024e392ff059deae08142b39132aa15144ad5b` using the fixed 64-seed,
16-order synthetic lifecycle matrix. It is neither a market replay nor a live
worker or execution-engine latency benchmark.

## Protocol

- Fresh checkouts on the same runner, checked against their declared commit
  IDs before and after measurement; reject tracked working-tree changes.
- One validated warmup per revision, followed by eight measured pairs with
  alternating AB/BA order to reduce order effects.
- Each invocation starts a fresh isolated Python interpreter using a fixed
  child program, a temporary working directory and a minimal environment.
  Time is measured from the parent with a monotonic clock, including process
  startup, import, fixture generation, workload and serialization.
- The complete canonical output must match a frozen SHA-256, not merely a
  self-reported pass count. Each sample must complete within five seconds.
- The report preserves every sample, per-revision median (integer ns),
  maxima and exact median of paired candidate/baseline ratios. At least
  six of eight ratios above 1.25 or below its reciprocal (0.8) yield a
  directional review warning. This is descriptive, not a significance test.
- CI fails on inaccurate output, failed execution or budget breach; noisy
  relative timing alone does not automatically fail the workflow.
- The pinned workload and baseline require explicit maintainer review to
  change. Do not update the pin to hide a correctness change.

## Running manually

From a clean candidate checkout, with a separate clean baseline checkout:

```sh
PYTHONPATH=src python -m scorpion.hive_matched_benchmark \
  --baseline /path/to/pinned-baseline \
  --candidate . --revision "$(git rev-parse HEAD)"
```

HIVE Fastlane retains `hive-matched-benchmark.json` alongside other synthetic
qualification artifacts. Reports are not independently signed or trustworthy
if the runner or candidate repository is compromised. Fresh subprocesses
isolate interpreter state, not hostile code; run trusted revisions only.
Tracked-clean checks do not attest untracked files or the environment.
The CI job has no broker credentials and the benchmark implements no network,
broker, Discord or deployment calls.

## Next evidence boundary

A sustained comparison on a dedicated worker with pinned hardware,
real authorized capture, resource isolation, queue-depth data, load and
paper-fill reconciliation is still needed. No market alpha, profitability,
production latency or trading permission follows from a synthetic benchmark.
