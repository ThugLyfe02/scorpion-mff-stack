# APEX XXI — Native outcome reconstruction and prospective calibration

Research-only. This wave does not decide, authorize, reserve or send an order.
It does not train a forecaster or promote a strategy. No actual provider fill,
exchange queue, data completeness or realized return is established.

## Native accountability reconstruction

Wave XX preserves signed declarations, including missing ones. Wave XXI
independently recomputes a narrowly specified fixed-horizon BBO model using
the entire signed normalized MBP-1 capture, admitted via `admit_native`.
The model fingerprint is `stable_hash(("apex-fixed-horizon-bbo-v1", model))`.
Reuse the exact Wave XX campaign, sealed protocol, decisions and declarations.
The capture review key must differ from the outcome declaration, custodian,
and decision reviewer keys. An outcome's evidence hash must reference the
actual recomputed admission report; its proof cannot precede the capture
review. Mismatches are reported, not reconciled by trusting either source.
No declaration or capture can remove an intent from the report.

The decision anchor is the signed Wave XX decision time or intent expiry for a
missing decision, as specified by Wave XX. These anchors are not equivalent
treatment assignments. Compare them descriptively only.

The replay uses the first strictly subsequent event and modeled receive clock
inside the predeclared wait, at both entry and horizon. It uses the exact
dated contract, direction, full quantity, adverse tick stress and two-sided
fee. Both BBO depths must cover quantity throughout; stale/gapped books,
ambiguous capture windows and unavailable endpoints remain unknown. Requiring
both depths throughout is deliberately conservative, not a model of actual
required queue capacity. A single admitted segment must cover the entire
window; a multi-segment stitch is not supported. Every modeled result retains
the endpoints, midpoint movement (twice cents to preserve half-ticks),
friction (twice cents) and worst observed hypothetical liquidation mark.
This mark is not a bound on adverse excursions between recorded quotes.
Arithmetic: twice-net = twice-midpoint minus twice-friction.

## Prospective calibration

A different sealed calibration protocol fixes the precise dated campaign, a
declared forecaster identity, BBO model, observation interval, horizon,
reference probability and evidence deadline before campaign start.
Each intent gets an anchor created_ms + observation_ms, fixed independently
of the submitted probability. Each signed forecast binds the protocol and
the exact intent and must fall at/after its creation and strictly before
the anchor. The event label is 1 iff the hypothetical BBO net is strictly
positive. Break-even is 0.

The Brier loss uses exact rational arithmetic. Every missing forecast and
missing label stays in the denominator. With missing label, both outcomes
are possible; with missing forecast, any probability from zero to one is
possible; extrema are calculated jointly with the fixed baseline loss.
Bounds on excess Brier are matched to the same label, not formed by treating
baseline and candidate observations independently. Reliability bins are fixed
in advance (10 percentage points, last includes 100%). Missing labels produce
frequency intervals; missing forecasts remain outside bins but in overall
bounds. The output is a finite-roster descriptive audit, not a confidence
interval or a statistical guarantee. No calibration fit is performed.

The report counts connected components and maximum concurrency of all
planned observation windows across contracts (including endpoint wait).
This exposes redundant overlapping labels; components are NOT independent
samples and do not estimate effective sample size. Signer clocks and
independence must be established externally; the forecaster hash does not
prove a model actually emitted a forecast. No code/artifact or vendor
identity is attested by this diagnostic. Independently preserve forecast
receipts before outcomes arrive.

## Operations

`python -m scorpion.apex_wave21_cli reconstruct --input INPUT
--input-sha256 HASH --trust TRUST --trust-sha256 HASH --out NEW_REPORT`

Same arguments with `calibrate` select the second mode. Both require input
authority RESEARCH_ONLY, and the campaign, protocol, seal and capture.
Capture contains segments, records and claim as in native admission.
Reconstruct adds reviewer and observer key IDs, model, decisions and outcomes
(as in Wave XX). Calibrate adds forecaster key ID and forecasts (each contains
forecast and claim). Model contains native policy and stress_ticks.
All output is local and exclusive-create, no broker operations.

## Limitations and follow-up

Neither pipeline establishes expected profit or a validated probability. The
model assumes crossing visible BBO with displayed depth, no queue, no
market impact beyond stated stress, and no observed broker latency.
The fixed-horizon path intentionally does not model partial exits, dynamic
risk budgets, or independent matching of actual paper-account fills. Previous
Wave XI path integrity and Wave X execution-gap diagnostics remain separate.
Atomic binding to a paper-journal transaction is not implemented here.
