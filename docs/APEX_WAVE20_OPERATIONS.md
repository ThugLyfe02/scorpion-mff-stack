# APEX XX — retrospective decision accountability

This is an offline decision-quality audit, not a trade recommender, broker
adapter, execution authorization, or autonomous promotion mechanism.
It complements Wave XIX's human-review-only verdict.

## Why retain the entire roster?

Reviewing profitable fills alone confounds selection, missing observations,
and data availability. The campaign's sealed intent roster defines the
population; every intent appears exactly once, including abstentions, missing
decisions and missing outcomes. Duplicate or foreign rows fail closed.
The report counts every blocker, preserving multi-reason abstentions.

## Protocol and timing

Before campaign start, the separately pinned custodian signs
`apex-accountability-protocol`: a stable hash of the protocol, binding the
entire campaign, modeled outcome definition, horizon, clipping cap and evidence
deadline. The campaign itself contains exact dated futures contracts, sizes
and directions. The account reviewer signs each original Wave XIX verdict
under `apex-accountability-decision`, hashing the protocol pin, intent ID and
full verdict. Ready verdicts must be signed before their expiry; decision
timestamps must fall inside the intent's lifetime. Report hashes and flags
are checked again; no caller-provided verdict grants authority.

An independent market-data reviewer declares an outcome under
`apex-accountability-outcome`, hashing the protocol pin and the Outcome
object. A modeled window starts at the decision signature timestamp (or
intent expiry when the decision is missing); its end is the specified horizon
later. Outcome evidence must follow that window and precede the deadline.
Numeric outcomes outside the dated contract period are rejected.
A null value remains unknown, never zero. Decisions and outcomes are signed
by distinct keys from the protocol custodian.

## Interpretation

The three buckets (ready for human review, abstain, missing decision) contain
known clipped net amounts and lower/upper sums obtained by replacing every
missing amount with negative/positive clipping cap. These are deterministic
bounds on a **clipped, hypothetical descriptive metric**, not monetary loss
limits, prediction intervals, confidence intervals or realized P&L.
The cap must be specified before the campaign; clipping can hide tails.
Different decision times and overlapping intents make bucket comparison
noncausal. A positive abstention bucket does not establish a missed profitable
trade; a negative bucket does not establish a validated risk signal.

The outcome signature is a normalized declaration, not raw market capture
recomputation. The evidence and model hashes support provenance only; they
do not establish that the underlying artifacts exist or are correct.
Likewise, key separation does not establish independent organizations, and
signer timestamps do not establish independently trusted time. Retain signed
records in independent append-only storage before outcomes arrive and reconcile
against native-data replay and independently observed paper execution.
Campaign membership is not the full market opportunity population.

## CLI

`python -m scorpion.apex_wave20_cli --input INPUT --input-sha256 HASH
--trust TRUST --trust-sha256 HASH --out NEW_REPORT`

Input JSON includes authority RESEARCH_ONLY, campaign, protocol, seal,
reviewer and observer key IDs, decisions (intent, verdict, claim), outcomes
(outcome, claim). Use dataclass field names and canonical JSON. The pinned
trust registry contains keys with distinct public material and roles.
The CLI uses current wall time, reads only local files, and refuses to overwrite
an output. It does not connect to any venue.

## Next validation gate

Derive outcome declarations from independently admitted native BBO replay with
exact dated-contract, quantity, direction, entry clock, exit horizon and model
binding. Independently establish decision receipt time and retain all revisions.
Do not treat these retrospective metrics as permission to change entry rules
or commit capital. No reservation path is modified by this wave.
