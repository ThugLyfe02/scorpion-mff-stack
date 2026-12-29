# Wave XIX — journal-backed paper entry review

This is a point-in-time advisory decision for one already declared paper
campaign intent. It is NOT a live or paper execution service, exposure
reservation, broker approval, automated order instruction or profit model.

Run:

```
python -m scorpion.apex_wave19_cli --input PRIVATE.json \
  --input-sha256 SHA --trust TRUST.json --trust-sha256 SHA \
  --journal PRIVATE.sqlite --out NEW_PRIVATE.json
```

Input authority RESEARCH_ONLY. Required fields: journal_audit (Wave IX audit
schema), intent_id, snapshot (Wave X normalized provider snapshot), source
(Signal, revision_sha256, observed_ms, state ACTIVE/REVOKED/AMBIGUOUS),
quote (dated Quote), qualification, portfolio, policy, evidence.
The CLI recomputes the exact local journal audit, then provider comparison
and portfolio stress reports. It does not read precomputed favorable
summaries. The account reviewer and observer must match the journal keys;
an externally retained checkpoint must still be provided and verified.

Six independently pinned keys: CUSTODIAN (policy), RESEARCHER (historical
qualification attestation and exact risk proposal), SOURCE_OBSERVER (source
revision), MARKET_DATA_REVIEWER (quote), PAPER_OBSERVER (snapshot and risk
state), ACCOUNT_REVIEWER (audit and portfolio rules). Claims use existing
domain-separated Ed25519 format. New domains/material:
- apex-entry-policy: stable_hash((strategy_sha256, policy)), pre-receipt
- apex-entry-qualification: stable_hash(qualification), pre-receipt
- apex-entry-source: stable_hash((campaign_sha256, intent, source))
- apex-entry-quote: stable_hash((campaign_sha256, intent, quote))
Remaining domains/material are the existing provider and portfolio claims.
Qualification has strategy_sha256, seal_sha256, evidence_sha256,
expires_ms, status PAPER_REVIEW_QUALIFIED or BLOCKED. This is an independent
attestation, not a recomputation of a historical qualification dossier.
A source observer attests to the supplied revision; it does not establish
that no later edit exists. Timestamp assertions are not authenticated clocks.

Portfolio input is single account only, with exact matching limit/provider,
state timestamp and export digest, proposed intent identity/symbol/root/side/
quantity, position and working-order roster reconstructed from the snapshot,
shocks, guard policy and signed evidence. The existing guard charges each
risk exposure without hedge credit and requires all four joint index shock
quadrants. Shocks are scenarios, not loss bounds.

Policy fixes maximum signal/source/quote/snapshot ages, spread, reference
displacement and immediate crossed spread plus declared two-sided fees.
Displayed depth must cover the intent on both sides. This is NOT a fill
probability or a prediction of later exit costs. Prior reservation attempts
for the same signal, even cancelled/rejected ones, block another entry.
The gate checks campaign open plus reserved plus candidate micro-equivalent
cap and full signed portfolio guard. Missing checkpoint, frozen journal,
unreconciled account, stale evidence and revoked/ambiguous source block.
Invalid/missing signatures, scope or schemas raise, and must be treated
as abstention by the caller. No fallback on errors.

Output is ABSTAIN with reason codes or PAPER_ENTRY_READY_FOR_HUMAN_REVIEW.
The expiry is exclusive and a point-in-time freshness limit, not a lease.
A subsequent journal change or source revision invalidates the review;
there is no atomic linkage from verdict to reservation or venue order.
The static campaign intent roster limits prospective dynamic use; the
operator must independently reconstruct the evidence and revalidate before
any supervised paper decision. No provider authentication or data collection
is performed by this command. No live orders or external paper orders
are submitted.
