# Forward research knowledge intake

The central evidence room now inventories Stock Finder's authenticated
prospective research certificates through `stock-poll --forward-certificates`.
This uses separate wire roles/slots from retrospective historical observations
and capture receipts. The source verifies exact retained journal prefixes and
projects aggregate quality metrics from the certificate-bound report. The
receiver verifies signatures, certificate and delta digests, monotonic scope
and journal accounting, known Brier score/missingness-bound consistency, and
the prior durable cursor. Transactional append precedes ACK; retries recover
the ACK from accepted history. An ACK not present in accepted history fails
closed. Stream and certificate identities are not pooled across streams.

A new key or stream requires operator-controlled rollout; preserve prior
artifacts and exchange directories. A new prediction recipe requires a new
stream, not a cursor rewind. Install the receiving release first, then update
the stock publisher. Existing retrospective intake is unaffected.

This is authenticated supplier evidence, not independent verification of
market truth. Projection includes directional Brier error vs historical prior,
calibrated/issued support, issued direction accuracy and deterministic bounds
under unknown outcomes. The review status is descriptive and requires at
least ten snapshots and 100 closed cases; favorable labels also require 90%
scored coverage. It is neither a confidence interval nor a validated edge,
capacity estimate, execution recommendation, brokerage authorization or
profit forecast. Exact market claims require separate independent receipts,
paper fills and holdout qualification.
