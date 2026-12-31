# Prospective execution-policy replication and cross-system research assets

The evidence collector and settlement verifier remain the authority for what
was observed. The new layer is a **research-only consumer**. It cannot route
orders, change exposure, promote a policy, or rewrite registered campaigns.

## Execution policy trial

The final 24 hours before a registered window starts, the settlement service
runs `scorpion-compound-ops execution-trials --lake ...`. It takes the latest
compatible already-settled training campaign. Exact pipeline, research policy,
requirements, code/verifier, runtime policy, subscription, liveness bounds and
grace must match. Training settlement must precede the holdout, and New York
session dates must be disjoint. No future data or user-selected discovery window
is admitted. Register future windows through the existing register command.

Every training grid is independently reproduced by the pinned campaign
verifier. The trial then checks the ordered modeled-grid identity commitment.
The fixed reference is CROSS at 250 ms. The other 34 style-delay combinations
compete only on the discovery sample, not per signal and not on test. Selection
maximizes the session-equal-weight lower bound, with deterministic tie breaks.
For a modeled paired value difference clipped to ±50 bps, unknown pairs
contribute their full [-50, +50] bound. These are **identification bounds for a
capped estimand**, not confidence intervals or bounds on real-world losses.
All eligible opportunities remain in the denominator. No passive queue fill
is invented. Observed depth is not an actual fill.

Default training requires ≥30 matched pairs, ≥3 matched session days, ≥90%
coverage, local observation liveness, session-balanced lower bound ≥0.5 bps,
and a positive minimum leave-one-session-out lower bound. Holdout requires
≥60 pairs and ≥5 days plus the other gates. Thresholds are fixed in the recipe
and code-hashed; they are descriptive research filters, not a validated
significance test, capacity certification or trading rule.

Exactly one immutable trial per holdout is serialized in the ledger. A
non-admissible discovery is retained as such; no challenger is retrospectively
substituted. After the holdout campaign settles, train selection and holdout
grids are reproduced; only the frozen action is scored against the same
reference. Even DESCRIPTIVE_REPLICATION_MET is never promotion authority.
The evidence room lists frozen, failed, unselected, pending and settled trials.
The ledger preserves full candidate/session metrics privately; the room
discloses counts and IDs. The timer exposes elapsed windows without trials,
including those with no compatible training history. It processes bounded
batches; the operator should review lag and integrity failures.

Independent witness operation remains optional and must be in a separate trust
domain. A local hash chain and clock alone are not externally attested
prospective timing. The actual deployed verifier and trial source versions
must be retained to settle old frozen work; an incompatible recipe fails
closed rather than recreating old evidence with new code. Existing campaign
verifier files were not changed in this extension, but deployment code
fingerprints change for new campaign configurations.

## Stock Finder independently reconstructed corpus

The evidence room independently reconstructs the historical review corpus at
each stream's latest accepted capture checkpoint. It replays source-index
hashes, original observation bodies, capture receipt hash chain and member
positions, using only its verified ledger prefix. No publisher atlas JSON or
self-reported counts are trusted. Observations ahead of the capture checkpoint
are not in this comparison. Streams are separate.

The resulting `review_projection_hash` must match Stock Finder's atlas
`review_projection_hash` **only when both observation and receipt anchors
match**. Unit IDs, all raw revision IDs, semantic variants, receipt IDs,
hashed context, cohort and quarantine causes are bound. The evidence room
exposes the commitment and counts, not symbols or member IDs. A mismatch at
equal anchors is a data-integrity incident, not an inconvenience to suppress.

These cohorts are historical supplied review examples and ambiguity memory,
not a prospective outcome model. Even an admitted artifact hash is a
declaration, not verification of artifact bytes or market-time availability.
There is no inference that a non-negative tag is a positive label. No actual P&L,
licensed redistribution rights, external timestamp or deployment claims follow
from hash parity.
