# Paper trade updates and incremental durable evidence

These changes extend the supervised paper worker. The default session remains
intent-only. A stream event is a provisional venue hint and cannot change an
order, release a reservation, establish cash or inventory, or certify a fill.

## Explicit streaming activation

Add `--paper-trade-updates` to the already authorized and pinned worker invocation.
The existing `--paper-stream-hints` spelling remains an alias and now uses the
same strict reconciliation fence; it no longer admits orders while disconnected
or while stream observations are ahead of REST:

```sh
python -m scorpion run-session --capture-market --authorize-paper-worker \
  --paper-trade-updates \
  --paper-worker-config /private/worker.json --paper-worker-sha256 WORKER_PIN \
  --paper-risk-policy /private/risk.json --paper-ledger /private/paper.db
```

The flag requires the existing worker authorization and its pre-open, account,
risk, latch, exit-limit and market-capture prerequisites. It grants no additional
execution discretion. Credentials remain the two existing paper-only environment
variables. No credentials, server payloads, account balance or token values are
written to the stream audit; event identities, raw-message hashes, receipt times
and monotonic notice-to-audit delay are recorded.

The transport uses only `wss://paper-api.alpaca.markets/stream`, with verified TLS,
no ambient proxy settings and a redirect refusal before credential transmission.
It sends only the documented `auth` and `listen` messages. It validates both the
authorization response and exact `trade_updates` subscription acknowledgement
before treating the connection as subscribed. Binary and text JSON frames are
supported; duplicate JSON keys, invalid frames and unsupported order scopes fail
closed. This follows the provider's [WebSocket protocol](https://docs.alpaca.markets/docs/websocket-streaming).

### Reconciliation is generation-fenced

Subscription starts with admission closed. Each accepted update increments a
dirty revision and closes admission immediately. The sole ledger writer performs
the existing independent REST account/order/position reconciliation. It clears
the stream gate only if all of the following hold:

- The socket is still subscribed in the same connection epoch and revision.
- No update or disconnection occurred during the REST read.
- Account reconciliation is clear; the pre-existing exception permits only the
  separately guarded exit after a terminal fill outside its route deadline.
- REST observations cover every latest stream hint with matching identity,
  non-regressing timestamps and quantities, and consistent terminal state.

A stable REST snapshot that lags a stream fill cannot clear admission. An absent
order cannot prove non-execution. Stream hints never update the ledger directly;
all existing reservation, cancellation, cash, exposure and operator exit checks
continue to run. The worker repeats its supervisor checks across the durable
reservation boundary and immediately before a submission. Those cooperative
checks cannot revoke an already in-flight HTTP request atomically.

Exact normalized duplicates do not trigger new work. Older updates cannot rewind
state and request another independent reconciliation. Conflicting order identity,
equal-time conflicting state, cumulative fill regression, terminal regression,
replacement chains, unsupported event types and bounds violations stop admission.
Trade corrections and busts require operator review; they are not silently mapped
onto ordinary fills. An external order, including one outside the supported paper
equity scope, cannot become an implicitly approved local order.

Disconnects immediately close the gate. At most three reconnect attempts follow
the first connection, with 1, 2 and 4 second waits. Reconnection requires fresh
authentication, subscription and REST reconciliation; it cannot resume a stopped
worker or clear a safety latch. Exhausting the retry budget faults the worker.
Shutdown cancels and joins the socket task and then follows the existing
independent reconcile/cancel/flat-account worker shutdown procedure.
Audit failures and latch-reporting failures are accumulated without skipping
attempts to cancel independently observed, already-known working orders. Failed
candidate processing and failed uncertainty reporting are both retained in the
raised exception group; a reporting failure cannot erase the original fault.

### Fixed resource and scheduling bounds

| Resource | Bound / behavior |
|---|---|
| Incoming frame | 256 KiB |
| Distinct observed client orders | 500 |
| Pending audit notices | 256; saturation is a sticky fault |
| Authentication/subscription wait | 5 seconds each |
| Transport heartbeat | 10 seconds; transport liveness is not event completeness |
| Buffered processing burst | Yield to the event loop after 16 frames |
| Stream-triggered REST coalescing | Minimum 3 seconds between ordinary stream refreshes |
| Existing idle / working REST sweep | 15 / 8 seconds, with earlier deadline checks |

The coalescing interval bounds repeated REST work; it is not a rate-limit guarantee.
Per-account provider limits and real host behavior still need pilot measurement.
During an event burst, new intents can be refused while the stream revision is
unreconciled. Their three-second admission budget is not extended to improve a
fill-rate metric. Such refusals remain in the candidate denominator and audit, with the explicit
`trade_stream_reconciliation_required` reason and stream epoch/revision. If an
unexpected processing fault interrupts a popped candidate, a candidate-specific
uncertainty record is retained without fabricating a non-execution disposition;
clean evidence admission then fails on incomplete disposition coverage.
No ordered exchange sequence or lossless event-replay claim is available from
this stream: periodic REST reconciliation remains active even on a quiet socket.

## Trusted writer view

The authorized session source enables `Journal(..., retain_durable_view=True)`.
Default journals, audit journals and standalone/manual commands retain their
previous behavior. The writer computes its SHA-256 incrementally and publishes
immutable encoded chunks in memory only after both journal fsync and durable
checkpoint publication succeed. A failure publishing the checkpoint produces no
durable capability, even if the journal file itself was already fsync'd.

`TrustedPaperJournalView` is bound to that exact active writer and path. It consumes
only new chunks, verifies their sequence, framing, byte count and cumulative hash
against the writer's published receipt, and parses each record once. It retains
only dispatch-relevant records and all continuity faults. Features are cached for
the verified prefix. Returned rows, receipts and features are deep copies so a
consumer cannot mutate the authenticated cache through a nested dictionary.

Both pre-reservation and pre-submission request checks use this capability. They
do not reopen mutable old journal bytes to form a decision. New writer-published
latches, market gaps or withdrawals still invalidate later dispatch immediately.
The candidate hash, deterministic schedule, quote freshness and ledger authority
checks are unchanged. The standalone `paper-order-submit` path continues to
hash and validate the complete durable disk prefix on every check.
The earlier `VerifiedPrefixReader` API is preserved for embedding callers and
the worker fallback. It rehashes every byte but reuses decoded rows, now returning
defensive copies so caller mutation cannot change authenticated cached content.

### Exact integrity claim and limits

The trusted view authenticates the current process's admitted, durably published
bytes. It is not an externally authenticated receipt, independent custody proof,
crash-resumable cache, or continuous whole-file tamper monitor. Path replacement,
missing files, truncation and an unexpected seal are sticky admission faults.
In-place modification of already admitted file bytes cannot change the cached
decision material, even when the real writer later appends more records. Full
on-disk verification is mandatory at close, so that corruption prevents a clean
receipt and downstream evidence admission.

File metadata cannot cryptographically prove that an old prefix is unchanged.
The trusted path therefore never treats it as such. Embedding integrations requiring
whole-file tamper detection before each dispatch can leave the Journal constructor
opt-in disabled and retain full-prefix validation; the authorized session CLI
enables the trusted view. Neither path protects against an
adversary able to execute arbitrary code inside the trusted worker process or
against storage hardware that lies about persistence. Independent checkpoint
custody and the existing post-close evidence workflow remain required.

The retained immutable encoded bytes are bounded by the journal's configured
total cap (64 MiB by default), in addition to the existing bounded pending queue.
The parsed view retains at most 10,000 relevant records; exceeding that bound
refuses work. Encoded chunks are released after a successful seal. Fresh objects
and a fresh session are required after a stop; no automatic restart is introduced.

## Verification

Focused tests exercise binary/text framing, handshake refusal, duplicate and
out-of-order updates, contradictory fills, REST lag, updates racing reconciliation,
disconnect/reconnect generations, notice overflow, redirect/proxy controls,
socket cancellation, and worker admission before/after reconciliation. They make
no authenticated broker calls.

Journal tests verify incremental byte/record counts, exact parity with the full
prefix request (including irrelevant market records), cache mutation isolation,
same-size old-prefix mutation followed by normal append, replacement/truncation,
sequence corruption, post-fsync checkpoint failure, memory bounds and refusal to
seal corrupted disk evidence. The performance claim is reduced repeated work:
an unchanged trusted prefix performs no further SHA-256 or JSON decoding of its
old bytes. This does not establish production latency, profitability or a higher
realized fill rate.

One local synthetic comparison used Python 3.13, a session-start record plus
4,096 market records (128-character payload each), 776,062 encoded bytes, and
50 repeated reads of an unchanged prefix. Only the session-start row was retained
for dispatch. The observed timings below isolate this evidence-reading work;
they exclude feature-intensive loads, ledger operations, broker requests, host
contention and actual market traffic.

| Work measured | Result |
|---|---:|
| Initial trusted-view hash and decode | 14.196 ms |
| 50 additional unchanged trusted-view reads, including defensive copies | 0.667 ms total |
| 50 complete standalone prefix revalidations | 874.553 ms total |
| Trusted path bytes hashed / records decoded across those reads | 776,062 / 4,097 |
| Complete revalidation bytes hashed / records decoded | 38,803,100 / 204,850 |

Operation-count regression tests enforce the repeated-work reduction. These
single-run timing observations are not a latency SLO, comparative host benchmark,
end-to-end execution speedup, or evidence of improved trading performance.

The [offline runtime laboratory](PAPER_RUNTIME_LAB.md) adds a reproducible fault
report and enumerates all 40 admissible schedules in its bounded stream/REST
interleaving model. It complements these tests without certifying the deployment.
