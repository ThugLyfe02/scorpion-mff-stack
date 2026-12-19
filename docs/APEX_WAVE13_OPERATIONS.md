# Wave XIII — forward source evidence, acquisition batching, paper opening

This wave is offline and non-authorizing. There is no Discord gateway client,
market-data purchase, brokerage login, or order transport. Provider credentials
must be provisioned securely outside the repository. Never paste a token into
an evidence document or commit it.

## 1. Forward receipt review

Use an authorized, independently operated message observer for the channels the
operator owns or is authorized to observe. Log creation, edit, and deletion
observations as they arrive, assigning monotone local sequences and declaring
every connection discontinuity. Hash the original records and content in the
private observer. Retain raw records privately, not in Git. Clock errors must be
independently measured; a platform creation timestamp is not receipt time.

Create a Scope, signed Batch records, and a final independent custodian
Checkpoint. Each batch pins the scope, previous signed batch digest, ordinal,
time interval, declared discontinuity and ordered observations. The final
checkpoint pins the number of batches, last digest and sequence. A checkpoint
must be retained independently. The first predecessor is 64 zeroes.
Run forward-receipts; gaps suppress all candidate receipts, repeated or revised
message IDs are withheld, and reported counts remain visible. The output's
Receipt objects can be independently reviewed and signed for the existing
Wave VI receipt bridge. The output alone does not authorize inclusion.
An observer can omit an event entirely; signatures and local sequences cannot
establish vendor completeness or clock accuracy.

## 2. Complete-cohort acquisition batches

Obtain the signed source/observer bridge and complete signed dispositions.
An INCLUDE must match an exact corroborated disposition, including its
conservative receipt upper bound. The Plan must equal the admitted chronological
roster. The policy requires MBP-1 only and peer context across NQ, MNQ, ES and MES.
Supply dated instrument bindings from an independently reviewed definition and
roll source. No continuous symbols are used.

The batches mode divides the full cohort into fixed chronological groups of
1–32 signals; each manifest permits at most 128 requests. Missing roll or
definition windows are reported, not silently dropped. The batch-budget mode
recomputes the entire plan and consumes a complete signed metadata-estimate
roster. It checks both per-batch and aggregate estimates against the same
global cost/byte caps. Even if each batch alone is under budget, their total
may be over budget. Overlapping batch requests may be counted more than once;
the estimate is conservative, not a promise of final charges. No automatic
optimization of the cohort on realized performance is allowed.

A passing report is not a purchase approval. Obtain real vendor estimates and
explicit variable-billing authorization through the existing signed acquisition
gate. Manage cumulative approval/actual invoice limits externally; no global
payment reservation or cross-campaign billing guarantee is implemented here.

## 3. PAPER opening evidence

Initialize the Wave IX paper journal for the independently reviewed campaign.
A genesis checkpoint can now be signed after the campaign approval and before
campaign start. No event can be recorded with an observation time before
campaign start. A signed non-genesis checkpoint still requires event chronology.

The opening mode requires the actual private journal, pristine independently
checkpointed audit, recent complete flat provider snapshot, matching paper
account and venue, account rules covering the entire campaign, and a distinct
custodian's signed review. Provider snapshot history must meet the policy floor.
Every planned entry is conservatively assumed potentially open at once: gross
micro-equivalent exposure and raw contract caps are checked without netting
directions or treating intent expiry as liquidation. This may reject campaigns
whose sequential execution would be feasible; that is intentional.

Snapshot claims provide traceable declarations, not proof of provider
authentication. The provider-specific authenticated read-only adapter and live
paper observations remain external prerequisites. No opening report grants
permission to place orders. Use Wave XII closing dossier after an independently
supervised campaign.

## Invocation

```
python -m scorpion.apex_wave13_cli MODE --input PRIVATE.json \
  --input-sha256 SHA256 --trust TRUST.json --trust-sha256 SHA256 \
  --out NEW_PRIVATE.json
```

Modes: forward-receipts, batches, batch-budget, opening. Opening also requires
--journal PRIVATE.sqlite. Set input authority to RESEARCH_ONLY. All inputs
are pinned and output creation is exclusive with mode 0600. Refer to the
dataclass definitions and existing Wave V/VI/IX schemas for nested evidence.
