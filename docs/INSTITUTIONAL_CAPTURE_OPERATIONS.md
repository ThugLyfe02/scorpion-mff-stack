# Institutional capture admission and research velocity

This is a private research boundary. It does not subscribe to a data feed, initiate
a broker order, grant a market-data license, or permit a strategy promotion.

## Capture

1. Operator creates a private (0700) dedicated state directory, private spool and
   receipt directories. A separate provisioner reviews the dataset's entitlement,
   scope and publisher mappings. Store the contractual reference as a digest;
   never put credentials or the agreement contents in the policy.
2. Producer and reviewer generate and retain separate Ed25519 signing keys outside
   this worker. Pin the canonical policy digest outside the capture host. Policy
   fields are defined in institutional_capture_spool.py; data class is either
   SYNTHETIC or DECLARED_ENTITLED.
3. Initialize one bounded journal per dataset/stream/instrument and policy epoch:
   python -m scorpion.institutional_capture_spool init --journal PATH --policy PATH
   --policy-pin HEX --as-of-ns NS
4. A licensed adapter writes canonical normalized segments to private immutable
   segment-00000001.json etc. using atomic publication, never in-place mutation.
   Segment contains policy digest, ordinal, prior head, created time, first record
   ordinal, normalized record digests and typed quote/print/book payloads. Producer
   signs signing_bytes("producer", segment). Independent reviewer verifies
   original source, clocks, licensing and mappings before signing the review object
   using signing_bytes("reviewer", review). The code verifies key separation,
   not organizational independence, source authenticity or contract compliance.
5. Run drain with --expected-head HEX --spool PATH --receipt NEW_PATH and the
   initialization arguments. The expected head comes from an external checkpoint,
   initially 64 zeroes. Up to eight contiguous segments are committed together.
   Missing next segment stops the prefix; malformed present segments roll back the
   whole transaction. No raw evidence is sent to a third party.
6. Independently retain and acknowledge the new head before the next drain.
   A crash between commit and receipt publication may leave the external head stale;
   stop and reconcile by independently reconstructing the exact candidate head
   from reviewed immutable spool envelopes and verifying the journal against it.
   Never infer the new trusted head merely from the database. Verify is read-only.
   Retain spool until independent acknowledgment. No automatic trust-on-restart.

The included timer is an opt-in deployment template, not a deployed perpetual
collector. It uses a supervisor-provided checkpoint, has no network capability,
and fails closed when that checkpoint is stale. A licensed capture producer and
independent reviewer must be deployed separately. Full journal replay verifies
the chain, event identity, correction continuity and L3 stream semantics; use
bounded epochs and archive externally instead of treating SQLite as a tick store.
No claim of native or direct-wire throughput is made.

## Research velocity

institutional_research_velocity.measure takes original benchmark plans, forecasts
and outcomes and recomputes paired Brier results. The resource meter signs the
exact benchmark digest, incremental declared cost, CPU time and observation window.
It rejects shared source/case/group identities, mixed data classes, overlapping
campaign windows, altered source forecasts and receipts; incomplete labels or
insufficient groups suppress aggregate scores. Scores include neutral abstentions
and retain negative gains. Mean equal-cohort gain divided by total declared
research cost/CPU is a portfolio diagnostic, not a marginal causal estimate.
The caller independently pins the meter key. No claim of authentic invoices,
trusted prospective timestamps, independence, profitability or alpha is implied.

## Remaining empirical qualification

Use the existing paper worker calibration on independently admitted broker evidence
and a pinned journal head. Do not substitute model-derived fills for actual broker
paper fills. Expose no proprietary raw event data or evidence hashes through a
commercial API until data rights and tenant isolation are reviewed. Profile actual
entitled capture batches on the intended host before selecting Rust/C++/FPGA
migration targets. Paper and synthetic evidence cannot certify live fills.
