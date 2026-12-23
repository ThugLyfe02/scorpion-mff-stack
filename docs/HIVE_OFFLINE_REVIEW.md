# HIVE offline artifact review

Unlike the fixed qualification harness, this CLI accepts variable-sized,
locally authored synthetic lifecycle artifacts. The transcript and separately
prepared terminal snapshot each require their own independently retained
SHA-256 pin. Pins identify bytes; they do not authenticate authors or prove
that independently generated evidence was actually independent.

The transcript schema is `synthetic-transcript-v1`, with `intents` (order_id,
quantity) and `events` (sequence, event_id, order_id, action, quantity).
The snapshot schema is `synthetic-snapshot-v1`, with `observations` (order_id,
state, filled). Events and terminal states follow the existing lifecycle
audit contract. Every listed field is required; unknown fields, duplicate
JSON keys, boolean quantities, invalid enums and digest mismatches refuse
review. Limits: 16 MiB per artifact, 10,000 intents, 100,000 events,
10,000 observations.

Use two independently retained artifact digests; computing both from current
files immediately before review does not establish independent custody.

```sh
python -m scorpion.hive_offline_review \
  --transcript synthetic-transcript.json --transcript-sha256 PIN_A \
  --snapshot synthetic-snapshot.json --snapshot-sha256 PIN_B > review.json
```

Use the same command with `--verify-report review.json` to compare the
retained report byte-for-byte with a fresh deterministic replay. Do not
redirect stdout back into the report being verified.

Exit 0: matched synthetic sample. Exit 1: well-formed but blocked audit;
retain the JSON explanation. Exit 2: invalid or mismatched artifact/report;
no success report emitted. Results are explicitly SYNTHETIC_REVIEW_ONLY and
external readiness remains NOT_TESTED.

No Discord, market feed, broker, order transport, live activation, vendor
authentication or automatic repair. This is a reusable offline research and
test artifact reviewer, not a production execution-authority certificate.
