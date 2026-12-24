# Offline chronological research and linear exposure review

Two independent reusable functions support offline, synthetic research.
No source feed, broker, market connection or order generation is included.

`review_pairs` accepts a frozen roster with integer timestamps in a consistent
caller-defined unit, a train/holdout window with embargo, receipt times,
gross modeled outcomes and explicit nonnegative costs in cents. The function
refuses future features, incomplete training outcomes, out-of-window decisions,
duplicate or missing roster rows. Holdout outcomes not received by report
cutoff are unknown. It reports exact rational bounds on clipped net paired
contrasts across the full holdout denominator. A complete mean is suppressed
whenever a pair is missing. These are descriptive bounds for a chosen bounded
quantity, not confidence intervals or realized returns. It does not select a
strategy or prove an independent holdout was kept secret.

`review_exposure` accepts uniquely identified hypothetical signed linear
currency exposures with group classifications and an explicit full set of
group shocks in basis points. It reports gross and net amounts, group gross
concentration and exact rational linear shock impact. No offsets hide gross
exposure. Missing or duplicate shock rows refuse review. It is not a derivative
pricing, margin, liquidation, liquidity or correlation model.

```sh
PYTHONPATH=src python -m scorpion.hive_research_review
```

The fixed synthetic CLI exercises both functions, emits input and report
digests, and fails on an unexpected result. Digests identify the selected
fixture, not authenticated source data or a licensing attestation. Fastlane
retains the generated evidence. Full CI runs the regression tests.
External data provenance, actual paper broker reconciliation, real execution
costs, historical matched-performance benchmarks and deployment remain
outside this module.
