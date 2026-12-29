# Wave XV — bounded research agents and execution fingerprints

This is an offline, deterministic research worker, not an LLM-agent with
arbitrary tools and not a trading service. It does not place orders, download
data, mutate a strategy, or approve its own outputs.

## Agent campaign

Seal a Campaign with a custodian Ed25519 claim in domain
apex-research-agent-seal. The campaign includes an explicit trust registry
digest (stable_hash of the public TrustKey objects sorted by key_id), deadline,
maximum attempt count, work budget and immutable tasks. The designated
RESEARCHER review key must be distinct from the CUSTODIAN. No signing keys,
provider keys or private evidence belong in Git.

Each task has a direct private JSON filename, exact SHA-256, dependency list,
declared uncertainty units and declared work units. The permitted modes are
atlas, repair, integrity, fragility, overlap, delay, redundancy, regimes and
fingerprint. These dispatch only to the existing offline Wave X/XI functions.
No shell, dynamic command, network, purchase or broker hook is registered.
The worker deterministically ranks currently eligible tasks by declared
uncertainty/work and then identity. This is an operator-supplied prioritization
heuristic, not an inferred value-of-information statistic. Work units are
reservation units, not CPU time, compute spend or strict runtime guarantees.

Use init to create a private SQLite journal, inspect to see the current queue,
step to reserve and execute a single task, or drain (max_steps 1–16) to execute
independent eligible tasks in a bounded invocation. CLI uses local wall-clock
time; this is not an independently authenticated timestamp. A task reserves
its units before any execution and records a canonical result plus SHA-256 or
a terminal failure. Replays of existing results validate bytes, dependency
review claims, budget and chronology. A process crash after reservation leaves an
unresolved reservation, not an implicit retry. A failed task is still charged.
The journal is private and transactionally serialized; it does not externally
anchor its history, so replacing or rolling back the file can erase local
attempts. Preserve independently retained backups and use a trusted host.
The worker checks expiry before dispatch, not a hard in-process kill deadline.

Use result to export an exact completed result for independent reconstruction.
Sign stable_hash((stable_hash(campaign), task, output_sha256, accept)) in domain
apex-research-agent-review. The review command requires that signed decision,
and only REVIEWED dependencies unlock downstream tasks. COMPLETE means the
operation produced output, not that its findings are positive or valid for
promotion. REJECTED/FAILED findings are retained; they cannot unlock dependent
tasks. Reviewers should inspect blockers and reproduce evidence, not accept a
result merely because execution succeeded. Neither a review nor a queue grants
strategy approval. The worker is invoked explicitly; no scheduled daemon
or unattended brokerage execution is enabled.

## Strategy redundancy

Wave XI redundancy reruns admitted native paths and their independent
arithmetic audit, binds a signed family of all arms/sessions, and reports each
pair across every delay/stress cell. Pairs must use matching dated symbols,
entry quantities and complete session paths. Exact modeled path equality
(including execution events and marks) is not merely high PnL correlation.
Session-level signed squared correlation is descriptive and only computed when
all matched observations are present and nondegenerate. Clipped difference
bounds retain unknown/unequal exposure. No automatic de-duplication or strategy
retirement occurs.

## Execution fingerprint

Wave X fingerprint recomputes signed paper markouts. Freeze latency bin
boundaries and rounding/clipping/sample thresholds before the campaign.
The reviewer signs the exact campaign/fills/markout scope after the campaign.
Group the complete supplied fill roster by dated futures root, entry/exit leg,
and fill receipt-minus-execution delay; this is not order submission latency.
Each group reports count, matched arrival benchmarks, quantities, clipped
adverse per-contract quantile bounds and outliers. Unknown observations span
[0, clip] for the clipped estimand. Per-fill quantiles weight fills equally,
not by quantity. Results do not prove causal latency effects or predict actual
future execution costs. The supplied roster is independently signed through
the existing markout workflow, not a guarantee of complete provider history.

## Invocation

```
python -m scorpion.apex_wave15_cli MODE --input PRIVATE.json \
  --input-sha256 SHA256 --trust TRUST.json --trust-sha256 SHA256 \
  --journal PRIVATE.sqlite --out NEW_PRIVATE.json
```

Modes: init, inspect, step, drain, result, review. Step/drain also require
--input-root PRIVATE_DIRECTORY. Input authority is RESEARCH_ONLY. Use the
existing Wave X/XI evidence schemas for task files. Outputs are exclusive and
private. No actual provider authentication, purchase or paper execution is
performed by this workflow.
