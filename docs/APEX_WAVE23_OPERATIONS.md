# APEX XXIII — historical research to supervised paper-review dossier

Purpose: connect Waves XIX and XXII so a locally reconstructed, current
paper-review verdict cannot be presented without its precommitted historical
evidence challenge. This is not a live recommendation, forecast of return,
execution instruction, strategy promotion, or authorization to reserve capital.

## Review plan

A custodian signs the review policy before the historical campaign begins,
domain `apex-paper-review-policy`, payload stable_hash(review_policy).
It binds strategy and seal fingerprints, the historical challenge, maximum
historical evidence age, minimum roster/component/root-side counts and a
maximum excess Brier score (millionths). No default thresholds are prescribed.
The score limit must be nonpositive; passing requires strictly below the
declared limit. These are conservative research checks, not evidence of profit.

The current campaign must begin after the historical calibration deadline.
No signal identity may appear in both campaigns. Same strategy and seal are
required, as is an exact current qualification binding to the reconstructed
historical report hash. Current qualification signing must occur at or after
the historical evidence deadline and before current signal receipt.
The custodian for the challenge, review policy and current entry policy must
be the same pinned identity.

## Runtime

The offline CLI reconstructs the Wave XXII report from signed raw normalized
captures and the forecast roster, then runs Wave XIX with the actual local
paper journal. It refuses caller-supplied serialized reports or verdicts
in place of these computations. Direct Python coordinate() is an internal
composition helper, not a standalone evidence-verification boundary:
callers must supply outputs of those verified computations.

The report preserves historical and current blockers separately and binds
both evidence fingerprints, the review policy, exact intent and expiration.
Historical blockers include stale evidence, shared capture provenance,
unresolved replication/stress, missing forecasts, insufficient count or
components, missing temporal/leave-one-component analysis, possible temporal
degradation, and failure of the precommitted forecast-error comparisons.
Root AND direction must match the current intent for cohort comparison.
No unknown is considered positive evidence. Review-ready is not a prediction
of economic success. Observational overlap groups do not establish independence.

Output states:

- ABSTAIN: historical checks or non-refreshable current checks block review.
- REFRESH_EVIDENCE: only explicitly listed transient current evidence checks
  block; a new signed snapshot and full recomputation are needed. An expired
  input verdict never becomes reusable.
- PAPER_CANDIDATE_FOR_HUMAN_REVIEW: no enumerated blockers, current verdict
  remains current. Human review and separate paper-account controls remain
  mandatory. No capital authority, order send or reservation follows.

A report is a point-in-time diagnostic, not a transaction. Journal state,
quotes and other evidence can change immediately after it is computed.
Do not use this report as a bearer token or order permission. Atomic
verdict-to-reservation binding is not implemented in this wave.

## CLI

`python -m scorpion.apex_wave23_cli --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --journal JOURNAL --out NEW_REPORT`

Input authority RESEARCH_ONLY; keys historical (Wave XXII input object
without its outer authority field), current (Wave XIX input object without
its outer authority field), review_policy, review_policy_seal.
The input/trust files are hash-pinned; output is exclusive-create. No
broker calls or live market-data subscription occur. Each invocation
reconstructs historical evidence, so this is not a low-latency service.
Further work: externally anchored receipt timestamps, dated-contract
calendar verification, genuine execution reconciliation, measured
data quality, independently supervised paper campaigns and operational
performance testing.
