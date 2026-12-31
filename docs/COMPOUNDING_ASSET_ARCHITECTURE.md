# Scorpion Compounding Asset Architecture

This layer converts research, execution evidence, and operational failures into durable assets without granting new trading authority.

## Non-negotiable boundary
Observation, research allocation, falsification, replication, evidence capture, quarantine recommendations, and failure-antibody creation may be autonomous. Strategy promotion, risk-limit relaxation, and live brokerage authority are not.

## Asset loop
Market observation -> evidence -> counterfactuals -> research -> falsification/replication -> knowledge asset -> challenger -> shadow evidence -> operator-controlled promotion.

### Strategy genealogy
Every candidate has a hypothesis hash, mechanism hash, explicit genes, parent lineage and status. Mutation is therefore inspectable rather than an untracked parameter search.

### Alpha cemetery
Failed strategies are retained with falsification and evidence hashes. Dead hypotheses are searchable institutional memory, preventing repeated rediscovery of economically equivalent failures.

### Knowledge assets
Negative results, execution findings, regime findings, calibration results, capacity findings and replication outcomes can be committed to an append-only event chain.

### Failure antibodies
A production/staging failure is not considered learned until it has a stable signature, a named invariant, a regression test and evidence. This makes reliability cumulative.

### Research portfolio
Research compute is allocated by information gain, economic value, novelty, replication need and falsification value, discounted for cost, correlation and authority risk. This is a research allocator only.

### Evidence room
A deterministic snapshot summarizes accumulated assets and stage-latency evidence and produces a content hash. It is a machine-readable diligence primitive, not a valuation claim.

## Existing primitives deliberately reused
Do not duplicate latency_value, execution_attribution, fill_calibration, counterfactual, research_experimentation, research_hypothesis_memory, stage_trace, delivery, replay, policy_bundle, quote_tape or execution_forensics. The compounding layer consumes their evidence.

## Next wiring
1. Emit knowledge assets from completed counterfactual/latency/fill-calibration campaigns.
2. Register strategy lineage at candidate creation and cemetery records at terminal rejection.
3. Generate failure antibodies only after a regression test exists and passes.
4. Publish evidence-room snapshots as CI artifacts.
5. Export research-only cross-repo observations to Stock Finder through a versioned, hash-bound schema. No reverse execution authority.
