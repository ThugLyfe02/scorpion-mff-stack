# Compounding evidence authority and opportunity-cost research

All services remain research/paper-only. Nothing here grants a strategy, agent,
operator or deployment permission to submit orders or spend compute funds.

## Independent paper statement reconciliation

Use two independent collection processes with distinct Ed25519 signing keys.
The execution journal collector and broker observer must normalize the same
paper account (a pinned pseudonym hash), session and half-open UTC interval.
A statement is an explicit assertion of complete capture, captured no more
than five minutes after the interval closes. The v1 order schema is limited
to integral quantity, **window-contained order lifecycles**: order filled
quantity must equal fills in the window. Carried open orders, partial opening
orders, fractional shares, corrections and external transfers require a new
schema; do not force them into this one. Signed opening/closing positions
must conserve quantity given the window's fills.

Use broker_observer and execution_journal collector software to construct the
payload containing account_hash, session_id, start, end, captured, complete,
orders, fills, opening, closing. The strict schemas and exact price format are
defined in broker_truth.py. Sign each payload using sign_statement with its
role (BROKER_OBSERVER or EXECUTION_JOURNAL). Store the private keys outside
the operator's evidence lake and export the pinned public keys.

```sh
scorpion-compound-ops broker-truth --lake /path/to/evidence.sqlite \
  --account-hash ACCOUNT_HASH \
  --journal-statement journal.json --broker-statement broker.json \
  --journal-public journal.pub --broker-public broker.pub
```

The immutable lake stores both signed statements and reconciliation findings;
the evidence room exposes only counts and failure categories. It rejects
shared keys, signatures that do not verify, unsupported live environments,
unmatched account/window identities, stale timestamps, overlapping windows
and changed revisions. Contiguous boundary positions and reuse of fill IDs
are checked against recorded history. Gaps are visible rather than considered
continuous evidence. Empty matched reports are not accepted as trade evidence.
A signed matching pair is not broker-native authentication, actual proof of
a market fill, independently supervised operational deployment, or a trading
approval. No broker network client or automatic collector is included;
independent operational credentials and isolation must be provisioned. The
operator must pin the account and key files outside the input statement spool.

## Forecast calibration observatory

The bounded service calls calibration-observatory after predictive-trials.
It reproduces the exact frozen hypothesis and scored holdout, recomputes
forecast durability receipts and compares their commitment to the original
score. The ten probability bins and side/spread partitions are predefined;
they are not fit to the holdout. In each bin, whole-cohort label uncertainty
gives lower/upper session-balanced observed-frequency-minus-forecast and Brier
bounds. Missing forecasts are not assigned fictional probabilities: the
full-cohort proper-score bound uses [0,1] uncertainty. Unknown outcomes cannot
be dropped. Direction refers to the registered horizon midpoint, not P&L.
A gap outside +/-0.10 with at least 30 labels on three sessions creates
a descriptive failure signature, not a significant result or auto-retraining
authorization. Archived old recipe versions are visible, not re-certified.

## Displayed-liquidity capacity sensitivity

After the truth oracle, capacity-observatory replays the fixed CROSS/250ms
benchmark against the original sealed quote IDs at 1x, 2x, 5x, 10x, 20x and
50x original hypothetical size. Full entry plus exit support is monotonic
under fixed displayed depth. Missingness bounds include all opportunities,
and conditional model economics are not unconditional returns. Divergence in
the underlying oracle blocks model-supported capacity calculations for that
campaign. This is not an AUM curve: real capacity needs actual participatory
fills, instrument multipliers, volume and market impact. No queue priority,
self-competition or consuming the same quote repeatedly is modeled.

## Failure research frontier

The timer deduplicates failure signatures from the paper truth, independent
execution model and calibration reports into immutable evidence-bound tickets.
Repeated reports are counted as recurrence, not independent replication.
The ticket describes the required falsification experiment or regression
fixture; it is not a claim that a regression has already been implemented.
Operator-provided cost estimates in integer cents can be allocated using
a proposed total budget and per-family cap. Unknown cost estimates can
never be fabricated; deferred work remains visible. No GPU/API call or
spend is initiated.

```sh
scorpion-compound-ops research-frontier --lake /path/to/evidence.sqlite
scorpion-compound-ops research-budget --lake /path/to/evidence.sqlite \
  --cost-estimates quoted-ticket-cents.json --budget-cents 10000 \
  --family-cap-cents 4000
```

The budget plan distinguishes a proposed cost from actual spend. It is a
deterministic priority queue, not an optimizer or proven research ROI.

These jobs rely on the existing independent witness service to externally
retain prefix anchors when actually deployed. Local hashes and collector
signatures do not independently certify event truth or timestamp. No author
may promote their own research into capital or redefine success gates.

## Regime fingerprints and execution failure replay

The regime-memory job derives a stable, predeclared liquidity taxonomy
from the last admissible observed quote strictly before the signal. It
retains unknown context, counts every eligible signal, seals fingerprint
membership, and summarizes fixed-benchmark executable-model value within
each context. It compares the most recent compatible nonoverlapping
campaign by total-variation distance of regime composition and bounded
changes in clipped modeled value. It cannot establish an alpha half-life,
causal regime predictor, or a future return. Missing outcomes remain bounds.

The failure-replay job consumes execution reference failure tickets only.
It replays the same sealed original opportunities and quote commitment
using the installed independent reference recipe. Each ticket/reference
recipe combination is immutable. The job caches replays shared by multiple
tickets within a batch. Outcomes distinguish reproducing the original
failure, a different divergence, and not reproducing the original failure
on the same input. None of these is new market evidence, a repaired
regression, independently implemented scientific replication, or permission
to deploy. Old primary verifier versions require their archived build.
Broker failure tickets require external collector evidence and calibration
tickets require future prospectively registered cohorts; they are not
marked complete by the execution replay worker.
