# Cross-system evidence yield and research lineage

## Detached authenticated evidence yield

The existing forward checkpoint remains the primary accepted certificate. The
Stock Finder reporting sidecar uses a separate domain-separated stream derived
from the original stream hash. It cannot overwrite original forward slots. The
producer only exports the exact certificate acknowledged by the authenticated
forward consumer, independently replays the retained journal prefix and builds
the decision-quality trajectory and yield account from that prefix. Existing
immutable sidecar slots remain pinned to their original reporting recipe.

The MFF consumer verifies the HMAC envelope, accepted certificate identity,
scope ordering, candidate/session/label conservation, bounded closed dispositions,
block counts, monotonic growth and duplicate/reordered revisions. An unauthenticated
or unmatched sidecar cannot grant knowledge credit. Session-closed counts are
subsets of individually closed forecast counts, not assumed equal.

Each account is cumulative; the evidence room reports latest per-stream scope
accounts, incremental snapshot/label counts since the initial received checkpoint
and forward checkpoints without yield sidecars. No cross-stream performance is
pooled. A new reporting recipe does not inherit old failure-signature counts.
Missing intermediate sidecars are visible and the receiver can accept a later
acknowledged checkpoint without pretending to have observed the missing ones.

The receiver authenticates transport and reconciles claimed accounting; it cannot
independently verify the producer's underlying market observations. No independent
market validation, ROI, fills or promotion authority is claimed. Existing forward
certificates and scanner semantic identities are not changed.

Enable the existing MFF stock-consumer option `--yield-certificates` (included in
the service template), and install/enable the separate Stock Finder
`scorpion-stock-yield.timer`. Preserve the existing shared exchange key, directory
permissions and STOP/NO_TRADE controls. Deploy both repositories together. No
service has been installed or started by the code build.

## Cross-family research lineage

The settlement service runs `scorpion-compound-ops research-lineage --lake ...`.
It binds execution trials, liquidity genomes and predictive plans to the training
report, prospectively committed holdout and actual settled score. It validates
causal ordering, one score per family/holdout, and original registration lineage.

For each scored attempt it records the preceding scored attempts that share a
holdout registration, overlap in market time, reuse a training registration, or
use a previously scored holdout as training. These distinctions prevent confusing
multiple model evaluations with independently replicated market evidence. A
disjoint interval alone does not establish statistical independence, and using a
resolved older holdout in later walk-forward training is not automatically
contamination. No frozen plan or original qualification gate is changed.

The durable audit is derived from the score-time prefix, so later evidence cannot
rewrite an earlier assessment. Inventory recomputes linkage and counts scored
attempts separately from unique holdout registrations. The observer flags review,
not a trading or automatic model-promotion gate.
