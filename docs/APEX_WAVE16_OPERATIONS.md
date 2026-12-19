# Wave XVI — Anchored research memory and reproducibility

## What changed

Wave XV now dispatches three additional existing native diagnostics: fixed-grid
NQ/ES lag analysis, four-way delay/exit-policy attribution, and capacity
frontier analysis. These are offline only, use the same signed capture
admission, and do not acquire data or authorize orders. The factorial
comparison is a modeled counterfactual, not identification of causal effects.
Cross-market lag is retrospective, not a tradable lead-time estimate.
The capacity frontier is a simulation, not funded-account approval.

Wave XVI links immutable task fingerprints to signed checkpoint chains. A
third distinct key (SOURCE_OBSERVER) must be in the same pinned registry as the
campaign custodian and independent research reviewer. Retain the latest
complete signed chain outside the worker filesystem; do not regenerate or
select an older chain after a loss. A checkpoint binds the campaign, seal,
custodian, reviewer, ordinal, preceding signed checkpoint hash, observation
time, and exact task outcomes. Sign stable_hash(anchor) under
apex-agent-checkpoint. Signing is external to this tool.

## CLI

```
python -m scorpion.apex_wave16_cli MODE --input PRIVATE.json \
  --input-sha256 SHA --trust TRUST.json --trust-sha256 SHA \
  --out NEW_PRIVATE.json
```

All input authority must be RESEARCH_ONLY. Modes other than memory require
--journal. Guarded-step and challenge additionally require --input-root.
Bundle contains campaign, seal, reviewer_key, observer_key, and chain (a list
of objects each containing anchor and claim). An initial snapshot uses an
empty chain; subsequent snapshots require the verified prior chain. The
snapshot is unsigned until independently observed and signed. Anchor-check
reconciles the current journal to the complete supplied chain. Guarded-step
rejects regression inside the same SQLite transaction as work reservation.
Existing Wave XV CLI is not made anchor-mandatory; use guarded-step for this
assurance. A checkpoint can only detect regressions relative to the latest
externally retained anchor provided to the system. Unanchored progress,
rollback to a stale anchor, observer collusion and host/clock compromise
remain possible. Checkpoint chain length is limited to 256.

Challenge reruns exactly one hash-pinned input from the latest signed anchor,
compares the canonical output hash, and reports MATCH, MISMATCH, or
REPLAY_FAILED. It does not write the journal, change a review decision, or
prove independent algorithmic correctness. It is explicitly invoked outside
the campaign work budget; use an external resource cap. Different versions,
platforms or legitimate algorithm changes can yield different output hashes.
A matching deterministic result does not establish economic alpha.

Memory accepts a supplied roster of up to 32 bundles and verifies each full
chain. The graph consolidates exact mode/input hashes, keeps every occurrence
and review state, and links dependency fingerprints. Divergent result hashes
or opposing reviews are flagged as conflicts; pending registrations are not
completed evidence. No semantic strategy equivalence, independence, or global
experiment completeness is inferred. Priorities accepts a bundle and history
roster; ranks eligible pending tasks with conflicts first, unseen inputs next,
then repeats, using declared uncertainty per declared work unit as a tie
breaker. This is advisory only, not an estimated value of information or a
strategy allocator. Actual scheduling remains the sealed campaign policy.

The latest signed anchor and campaign roster must be privately preserved.
No keys, raw market data or private results are committed. No actual paper
account authentication, provider calls, live orders or trade promotions occur.
