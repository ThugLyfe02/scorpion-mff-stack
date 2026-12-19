# APEX XXVIII — walk-forward economic witness and supervised shadow gate

This is a further PAPER-only veto. It does not recommend live trades,
authenticate a venue, establish expected profit, or transmit orders.

## Frozen historical experiment

Seal a policy with the exact ordered TRAIN/HOLDOUT campaign and protocol
hashes, matching strategy/seal and economic model fingerprint (execution
lag/age/gap, delays/horizon, stresses, costs, shock/risk constraints, hurdle,
clip, input freshness and forecaster). Require at least two campaigns in each
phase; all training precedes holdout; campaign observation periods and
deadlines may not overlap. Duplicate signal identities across folds and raw
export identity reuse across folds are rejected by the CLI. The CLI
reconstructs every Wave XXVII tournament from signed inputs, not submitted
report JSON. Every holdout also requires the recomputed Wave XXVII independent
admission dossier. Review of each nonfinal admitted fold must precede the
next fold. The final history review must follow all independent reviews.

Count all windows, abstentions, blocked and multi-selection windows.
The economic witness is scoped only to selected singleton portfolios, matched
exactly by futures root, side, quantity, entry delay and contract fee.
Do not pool mini/micro liquidity, quantity, long/short or delayed-entry
outcomes. Multi-selection windows do not contribute to singleton calibration.
A missing chosen replay cell remains unknown, not zero. The strict scope
can leave numerous legitimate candidates unsupported.

For each cohort calculate a haircut as the largest nonnegative observed
training overstatement: declared robust score minus minimum raw modeled
net across the predeclared stress/fee grid. The haircut is frozen using
training only. It is not a statistical interval, worst possible loss, or
guarantee. Holdout uses the same haircut, reports misses (unknown counts
as possible misses), requires a minimum adjusted score, sample and campaign
floors and positive worst leave-one-holdout-campaign-out mean of modeled
net. These are descriptive robustness checks; no assumption of independent
market outcomes or estimated probability is made. This evaluates a selected
cohort, not all possible opportunities or independent realized returns.

## Fresh paper review

A separate researcher signs the historical report before the current
campaign; the pinned forecaster signs a current baseline-net estimate
(after intent creation), binding exact current campaign, intent, history
and model fingerprints. The CLI recomputes historical evidence at that
signed historical review timestamp and recomputes Wave XXIII current
journal-backed review, using the existing portfolio, source, quote, and
qualification checks. Repeated historical source signals fail scope.

Compare the immediate candidate to its exact cohort. Subtract maximum
extra stress/round-trip fee and the TRAIN haircut from the declared baseline
net score. The original current decision must already be ready, the
economic cohort must be eligible, the adjusted score must clear the sealed
floor, and history/estimate/current review deadlines must remain valid.
A current signed estimate is a declaration, not independent price prediction.
Any mismatch, unknown or insufficient evidence blocks or fails closed.

The resulting witness carries no order authority. On the optional
reserve-shadow path, require a separate account-reviewer signature over
the exact witness, original dossier/verdict and reservation event, as well
as all existing Wave XXIV signatures. Recompute before consuming, use the
existing atomic journal compare-and-swap, and enforce the shorter witness
expiry during the transaction, including before commit. Expiry rolls
back even after insertion. The receipt is a local SHADOW reservation,
not a routed or filled order. Legacy Wave XXIV remains unchanged; adopting
this stricter path is explicit, not a mandatory migration of all clients.

## CLI

```bash
PYTHONPATH=src python -m scorpion.apex_wave28_cli history \
  --input history.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --out history-report.json
PYTHONPATH=src python -m scorpion.apex_wave28_cli review \
  --input review.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --journal shadow.sqlite --out witness.json
PYTHONPATH=src python -m scorpion.apex_wave28_cli reserve-shadow \
  --input reservation.json --input-sha256 INPUT_SHA --trust trust.json \
  --trust-sha256 TRUST_SHA --journal shadow.sqlite --out receipt.json
```

History input: authority RESEARCH_ONLY, policy, seal, folds (tournament
input and independent admission input without its duplicate tournament;
null allowed for training). Review input: authority RESEARCH_ONLY, history
(without authority), history_claim, paper_review (Wave XXIII input),
estimate, estimate_claim. Reservation input: authority
SUPERVISED_PAPER_SHADOW_ONLY, review (without authority), review_ms,
economic_claim, review_claim, event, event_claim. Output is exclusive/private,
fsynced. No new broker connector or autonomous worker permission.
