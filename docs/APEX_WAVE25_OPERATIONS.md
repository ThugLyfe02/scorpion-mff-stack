# APEX XXV — full-roster outcome accountability

Offline, declared PAPER outcomes only. This is not an authenticated broker
adapter, causal regret analysis, evidence of live ROI, or trade authority.

## Why

Wave X execution-gap diagnostics require matched full round trips. This
complementary audit uses the entire sealed Wave XX intent roster, including
unattempted, rejected, cancelled, partial, unresolved and full outcomes.
A retrospective dataset limited to successfully filled trades can obscure
selection and missing-outcome problems.

## Inputs and binding

Seal Policy before campaign start with a CUSTODIAN claim:
apex-outcome-accountability-policy over stable_hash(policy). Bind the
existing Wave XX protocol hash, declared snapshot age bound and clipped
gap cap. The original protocol seal and signed decision roster remain
mandatory. Independently signed normalized market capture must match the
predeclared model hash and evidence deadline. Reconstruct the hypothetical
fixed-horizon path using Wave XXI Replay, anchored at each signed decision
or intent expiry if missing (Wave XX convention).

The CLI retrieves a current signed checkpoint from the actual local
journal and recomputes provider comparison against the supplied signed
normalized account snapshot. Snapshot observation must follow campaign
expiry and both snapshot/capture claims must precede protocol deadline.
The historical comparison evaluation time is the snapshot signature time,
not a representation of current account freshness. Account reviewer and
snapshot observer must match journal binding; the custodian and market-data
reviewer must be distinct. Claims establish declared evidence, not genuine
exchange origin or trusted external clocks.

## Metrics

Every intent has a state. UNATTEMPTED, REJECTED_NO_FILL and TERMINAL_NO_FILL
can carry zero declared paper net ONLY after complete matching signed
snapshot, no working orders for that intent, and zero filled quantity.
They are scoped to the observed cutoff; no guarantee against later fills.
PARTIAL_ROUND_TRIP and FULL_ROUND_TRIP use exact signed fill cash flows
and fees only after entry/exit quantities match and no working orders remain.
Any account reconciliation blocker makes all paper outcomes unknown.
Open or outstanding intent risk is also unknown even with reconciled account
snapshot; local entered and exited counts are retained as local declarations.

Compare full-intent hypothetical net to actual declared paper net, including
zero and partial realizations. The difference is descriptive: it mixes
decision selection, timing, quantities, exit rules, model assumptions,
and venue behavior. Do not call it causal execution cost or missed profit.
Unknown outcomes remain unknown. Each known gap is clipped to the
precommitted cap; unknown contributes the full negative-to-positive clipped
range. Cohorts by root, recorded decision and terminal state retain all
intents; bounds are on clipped sums only, not possible dollar losses.

Record whether local entry reservation timestamps precede a recorded
ready review or occur after its expiry; absence of a recorded review is
flagged. Within-window chronology does not prove Wave XXIV guard was used,
nor authority. The gap between first paper entry execution timestamp and
modeled first entry clock is descriptive, not measured latency: these
clocks may have different origins and the modeled time includes lag
assumptions. No paper fill is invented from the model.

## CLI

python -m scorpion.apex_wave25_cli --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --journal JOURNAL --out NEW_REPORT

Input authority RESEARCH_ONLY. Fields: journal_audit (Wave IX audit input),
protocol, protocol_seal, policy, policy_seal, decisions (Wave XX format),
snapshot, snapshot_claim, audit_claim, capture (Wave XXI format), model.
Inputs hash pinned; output exclusive-create. No journal mutation, provider
connection, or live execution. The account snapshot is normalized signed
observer evidence, not broker authentication. This diagnostic is bounded
historical research and does not train a policy or recommend a trade.

Wave XXIV repair: use collections.abc.Callable and collapse the redundant
nested precommit expiry check (no change to intended guard behavior).
