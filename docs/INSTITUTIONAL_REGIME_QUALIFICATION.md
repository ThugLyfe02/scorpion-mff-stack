# Regime qualification, failure memory and distribution stress

This is research-only probability-model evidence. It is not an alpha
claim, return forecast, trading rule, model promotion gate, or broker API.

## Frozen inputs

A regime policy binds the exact existing benchmark plan digest, its
declared freeze clock, candidate revision, classifier public key and
recipe digest, a fixed ordered roster of at least two declared regimes
(CALM, EVENT_RISK, ILLIQUID, OTHER, RANGE_BOUND, STRESSED, TRANSITION,
TRENDING), minimum groups (at least five per regime), forecast coverage,
mean/worst-group/shifted gain thresholds, confidence cutoff, and
total-variation radius in parts per million. The schema is
`scorpion.regime-qualification-policy.v1` with authority RESEARCH_ONLY.
The policy's complete canonical SHA-256 digest must be pinned.

Every regime classification is an envelope with a payload and Ed25519
signature over `signing_bytes(payload)`. Payload fields are schema
`scorpion.regime-classification.v1`, authority RESEARCH_ONLY,
policy_sha256, case, regime, known_ns, recipe_sha256, source_sha256.
The known clock must fall within the case's feature-start to decision
interval; source digests cannot repeat or masquerade as benchmark
feature/outcome source digests. One leakage group cannot span regimes.
Missing classifications remain in an explicit unclassified bucket.
A signature authenticates key control and declared contents, not actual
regime, classification method, clock, or data provenance. A separate
classifier operator and timestamp witness are deployment requirements.

## Diagnostics

The original benchmark evaluator checks the full case/model roster,
feature clocks, outcome clocks, embargoes and source commitments.
Within each regime:

- Equal-dependence-group Brier gain (baseline squared probability error
  minus candidate squared probability error).
- Worst declared dependence-group gain and worst leave-one-group-out
  gain; neither can be hidden by a large positive cohort mean.
- Both model coverages; missing forecasts and explicit abstentions
  retain their neutral 0.5 probability contribution.
- Missing labels, high-confidence false positives/negatives, and
  worse/better/tied baseline comparisons are counted explicitly.
- Insufficient groups or missing labels block that stratum's gain.
  Missing classifications block the overall cross-regime mixture.
- Equal-regime nominal gain and exact worst gain within a predeclared
  total-variation ball about equal regime weights. The optimizer
  transfers probability mass from highest to lowest gains, respecting
  nonnegativity, unit total mass and the shift budget. It does not
  estimate the real distribution of future regimes.
- Every computation uses exact rational arithmetic. No p-values,
  inferred causal explanation, expected return or empirical alpha.

Passing all thresholds means **review only**. The separate stressed gain
threshold can reject a cohort even when every individual stratum clears
its own threshold. Marginal observations cannot bypass other controls.

## Durable compounding workflow

1. Register the existing institutional learning plan as usual.
2. At the same declared freeze clock, append
   `scorpion.regime-qualification-registration.v1`, authority
   RESEARCH_ONLY, learning_plan_sha256 and policy. This must precede
   learning finalization. Each learning plan gets one regime policy;
   comparable claim-level classifier/threshold rules cannot drift.
3. Finalize the original learning result as usual. Then submit
   `scorpion.regime-qualification-finalize-input.v1`, authority
   RESEARCH_ONLY, learning_plan_sha256 and classifications.
   The existing asset journal rederives the complete result on every
   replay; imported or tampered result flags do not pass.
   Classification source digests are reserved against all journal
   sources. Finalization is one-shot, including incomplete outcomes.
4. Query `scorpion.regime-qualification-history-input.v1` with authority
   RESEARCH_ONLY and claim_sha256. All registered learning cohorts for
   that claim remain in the denominator, including missing regime
   registration/finalization. At least three cohorts with measurable
   shifted gain are needed for aggregate results; even positive
   aggregate gain cannot override failed thresholds.

Use the existing institutional_memory_cli with its private pinned
manifest, journal path, external expected head, as-of clock and output.
Historical journal replay checks exact recorded classifications and
their signatures, not just stored aggregate scores.

Read-only diagnostics are also available: the compounding CLI schema
`scorpion.regime-qualification-input.v1` accepts policy, policy_pin,
benchmark, evidence (forecasts and outcomes), classifications. The
memory CLI schema `scorpion.registered-regime-qualification-input.v1`
accepts learning_plan_sha256, policy, policy_pin, classifications;
it uses the finalized learning evidence already stored in the journal.
These retrospective diagnostic routes do not register prospective
evidence or enter durable qualification history.

This layer does not automatically allocate research funds, promote
models, or authorize any trade. The classifier's validity, independent
timestamping, actual ROI, usable sample size, and market data licensing
require separate evidence. Keep benchmark, signature and journal
artifacts private; no external data redistribution is authorized.

## Test

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_regime_qualification.py -v
```
