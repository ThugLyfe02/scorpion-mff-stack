# Offline runtime failure laboratory

`paper-runtime-lab` runs a fixed, reproducible set of failure rehearsals against
the real paper delivery ledger, dispatch/recovery/cancellation functions,
journal writer and stream gate. Every account, order, quote, clock and venue
response is synthetic. The command accepts no account, input database, transport,
credential or strategy parameters. It creates and removes its own private
temporary fixtures, and its venue has no network transport implementation.

```sh
python -m scorpion paper-runtime-lab --output /private/runtime-rehearsal.json
```

The report is `OFFLINE_REHEARSAL_ONLY`, with explicit false values for order,
resume, training, promotion and deployment-certification authority. A failed
invariant yields a failed report. An unexpected execution error prevents a clean
report. Output publication is exclusive, so an existing result is not replaced.

## What the laboratory demonstrates

| Rehearsal | Observed invariants |
| --- | --- |
| Submission response lost after synthetic acceptance | One submission; reservation persists; a missing subsequent order/lookup is not nonexecution; duplicate submission is refused |
| Cancellation response lost, followed by partial fill and terminal cancellation | One cancellation attempt; full reservation remains during uncertainty; terminal reconciliation releases only unfilled exposure and retains actual filled inventory |
| Terminal state regresses or a caller presents an old ledger parent | Regression and stale-parent access are refused without silently changing the accepted head |
| Old journal bytes change in place without changing file size | Trusted admitted bytes stay unchanged; standalone disk verification refuses the mutation; a corrupted journal cannot produce a clean seal |

These scenarios exercise the same production code paths, but use a synthetic
venue whose `submit_once` and `cancel_once` methods raise lost-response errors.
They do not make broker requests, validate broker contracts, measure venue
latency, or establish that any production account is flat.

## Exhaustive bounded interleavings

The laboratory enumerates five events: REST begins, a fill hint arrives, REST
completes, the socket disconnects, and the socket reconnects. It respects three
causal constraints: REST begins before completion; disconnect occurs before
reconnect; and a server hint is not received while the socket is disconnected.
For each admissible ordering it tests both a REST response that covers the fill
and one that lags it. This produces **40 schedules**.

An independent oracle checks each transition using causal event order and fill
coverage. It does not read the gate's private generation or reconciliation
fields. A result can clear admission only if the captured REST read remained
valid through its completion and covered the latest hint. A reconnect or fill
arriving during REST keeps admission closed. Every schedule and its expected and
observed readiness are included, so failures can be reproduced exactly.

This is exhaustive only for that finite event model. It is not a proof about
all thread schedules, transport behavior, process crashes, hardware faults or
broker states. Existing regression tests still cover durable commit crashes,
bounded queues, protocol refusal, parser behavior and shutdown failures.

## Reproducibility and evidence limits

The report pins the source bytes of eight relevant implementation modules and
the frozen strategy-rules identity. `evidence_sha256` is the stable hash of the
entire report with its own digest field set to an empty string. Runs against
identical source and rules produce identical reports; wall-clock elapsed time
and temporary paths are deliberately excluded.

Tests also deliberately break the generation fence and falsely release an
uncertain reservation. The laboratory must report those injected defects as
failures. Another test forbids opening any network socket and removes broker
credentials before running the entire laboratory twice.

Passing the laboratory supports regression review. It does not independently
attest the executing process, certify filesystem durability, establish separate
witness custody, authorize an account, or provide economic evidence. Authentic
paper campaign observation and independently reviewed reconciliation remain
necessary for those conclusions.
