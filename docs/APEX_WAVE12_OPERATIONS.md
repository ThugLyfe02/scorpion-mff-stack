# Wave XII: receipt, quote and decision evidence

All operations are private, offline and non-authorizing. No purchase, market
data entitlement, external paper session, funded-account qualification, or live
order is implied by these reports.

## Operational sequence

1. Run Wave V inventory over explicitly pinned call source files. Wave XII
   `receipt-queue` reports the entire roster without pretending archive
   display time is receipt time. Obtain original message exports, channel
   bindings, independently captured receipt logs and reviewed duplicate/exclude
   dispositions. `corroborated-queue` reruns the signed Wave VI receipt bridge;
   even its proposed inclusions require signed Wave V roster admission.
2. Only after admission, pin dated instrument definitions and active windows.
   Generate Wave V acquisition with `schemas=["mbp-1"]` and
   `peer_context=true`. Wave XII `quote-coverage` recomputes the manifest and
   checks every eligible signal for all four roots across the entire requested
   interval. Missing roots, non-directional calls and unbound roll windows
   remain visible. Coverage is not quote delivery or completeness; actual
   vendor estimate, billing ceiling, entitlement and signed acquisition
   approval remain separate from the manifest.
3. Admit independently reviewed native captures. Freeze the full family of
   sessions, one runner arm, delay and stress grid, extra cost levels, and
   clipping cap before the observation interval. `delay` reruns native paths
   and independent arithmetic audit. The observer supplies a full signed
   ALLOW/REJECT/UNKNOWN roster; known decisions must be recorded at the
   signal's received clock. A signature does not prove the asserted clock.
4. Review modeled return vs flat, delay vs zero-delay, selective policy vs
   always allow and selective policy vs flat. Report entire-cohort and
   session-conditioned bounds, known counts, foregone gains and avoided
   losses. Unobserved contrasts receive symmetric clipped bounds, never
   zero-filled. Costs are incremental round-trip cents per entry contract,
   on top of fees and modeled stress. No causal alpha, profitability or
   live-trading inference is established. The contrast is conditional on the
   selected arm and same dated symbol/quantity, not a lead-lag causal claim.
5. For an authenticated external paper campaign, record the provider's
   account environment, independent observer and approved account rules.
   Wave XII `dossier` reruns the durable journal audit, independent mark/fill
   join, and account snapshot comparison. It requires a pre-campaign
   custodian seal, separate account reviewer signature, complete mark window,
   exact matching campaign and audit digests, fresh post-campaign snapshot,
   flat journal and provider positions, minimum completed intents, and
   sampled liquidation drawdown evidence. Provider credentials and actually
   authenticated transport are still external prerequisites. A sampled
   drawdown cannot establish intragap survival or actual funded-firm approval.

## CLI

```
python -m scorpion.apex_wave12_cli MODE \
  --input PRIVATE.json --input-sha256 SHA256 \
  --trust TRUST.json --trust-sha256 SHA256 --out NEW_PRIVATE.json
```

For `dossier` also provide `--journal PRIVATE.sqlite`. Input authority must
be RESEARCH_ONLY. Output uses exclusive creation and mode 0600. See the
existing Wave V, VI, IX, X and XI schemas for the composed inputs. In dossier,
reconcile and snapshot are the corresponding Wave IX/X command inputs.

No private archives, messages, API credentials or account data belong in
Git. No automatic promotion pathway consumes these diagnostics.
