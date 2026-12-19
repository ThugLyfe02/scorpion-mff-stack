# APEX XXII — replication, fragility, and research remediation

This module extends Wave XXI rather than adding execution authority.
It provides research diagnostics and a deterministic research-remediation
finding list, not a trading recommendation, sizing rule or promotion gate.

## Protocol

The custodian seals `ChallengeProtocol` before campaign start, binding
the Wave XXI calibration protocol hash, a sorted stress-tick family
(2–8 values, first exactly the base model's stress), fixed epoch split
and spread threshold. Sign `apex-replication-protocol` over the stable
hash of the challenge object. The original calibration seal and every
forecast signature remain required. Four distinct trust keys bind the
custodian, forecaster and two market-data reviewers.

Both normalized captures independently pass the full native admission and
Wave XXI calibration algorithm. The same sealed intent roster, forecasts,
quantity, horizon, and modeled clocks are used. No cells can be dropped.
Every additional stress value recomputes the exact fixed-horizon path
against each capture. Each replay has the existing four-million-unit
work bound. A cell records both paths, and MATCH, DISAGREEMENT or
UNAVAILABLE. Match compares exact net cents and endpoint clocks; it
does not assert full path, vendor, or execution identity.

When all predefined cells have known outcomes and agree on the strictly
positive/nonpositive outcome label, a consensus label is retained. If
any cell is unknown or labels disagree, it is unknown, not negative or
zero. Exact Brier excess bounds against the same reference probability
are recomputed, retaining missing forecasts and labels. Consensus under
a finite stress family is not an estimate of real-world robustness.

## Cohorts and provenance

- Detect byte-equivalent normalized record tuples and intersect declared
  original-export hashes across captures. Distinct signer keys alone do
  not establish source or organizational independence. The provenance
  indicators are incomplete: repackaged data can evade exact equality.
- Compare descriptive cohorts by root, side, fixed early/late epoch and
  pre-anchor observed spread regime. The latter uses the last strictly
  prior modeled receive clock, rejects stale/gapped observations, and
  reports disagreement or unknown instead of selecting a convenient
  capture. It is only a spread cohort, not a persistent market regime.
- Quantify outcome sensitivity across the fixed stress lattice, retaining
  raw path monetary decomposition and endpoint clocks.
- Use connected planned observation windows across instruments, then
  report the largest upper excess-score bound after deleting any one
  component. No component is claimed independent; when only one exists,
  leave-one-component-out is unavailable.
- Bound late-minus-early excess Brier difference using outer interval
  subtraction. An increase is descriptive and can reflect case mix,
  costs, missingness or distribution change, not established alpha decay.
  Empty cohorts are omitted and an absent epoch makes the difference null.

Deterministic findings identify specific research work: reconcile capture
disagreements, repair coverage, collect nonoverlapping windows, reconcile
missing forecast receipts, inspect shared provenance, investigate
sensitivity and inspect late-epoch score increases. An empty findings list
does not imply investment readiness or expected profit. All outputs are
hypothetical research only. Signed timestamps do not establish independent
receipt time. No fills, broker authentication, actual liquidation,
distributional guarantees, position sizing or portfolio risk optimization
are included.

## CLI

`python -m scorpion.apex_wave22_cli --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --out NEW_REPORT`

The JSON authority is RESEARCH_ONLY. Data fields: campaign, calibration
(Wave XXI protocol), calibration_seal, challenge, challenge_seal,
forecaster key ID, forecasts (forecast/claim pairs), primary and secondary
(capture objects with segments/records/claim). Keys are pinned in the
trust JSON. Output is exclusive-create, local and never routes orders.

Wave XXI type-check repair: explicit annotation for the overlap edge list;
no behavior change.
