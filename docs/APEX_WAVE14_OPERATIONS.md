# Wave XIV — durable evidence, experiment exposure, gap calibration

These are offline internal research controls. They never authorize purchases,
trade execution, promotion or connection to a live account.

## Receipt spool

An authorized external source observer signs batches per Wave XIII. Create a
private spool with pinned Scope and SOURCE_OBSERVER key, then append the signed
batches in sequence. SQLite serializes competing writers with BEGIN IMMEDIATE;
each append replays and verifies the chain and scoped observations, enforces
canonical JSON and checks the next ordinal/predecessor. Local storage is
bounded and private. Keep the spool on a trusted local filesystem; backups and
external signed checkpoint retention remain operational responsibilities.

Use spool-head to obtain the exact chain head. The independent custodian signs
a final Wave XIII Checkpoint over the scope hash, count, head and last sequence.
spool-export requires that exact independently retained checkpoint and runs
the full Wave XIII capture review. Gaps or discontinuities suppress receipts.
An observer may still omit an event, and an uncheckpointed tail can still be
lost. No gateway completeness, clock accuracy, or provider authentication is
established. No raw Discord content is stored by this spool.

## Registered experiment exposure

Record the exact signed native seal, train/holdout plans and time-bounded
sessions, the prior signed experiment hash and ordinal. The researcher signs
the experiment and seal claim as the disclosure; a custodian signs a checkpoint
over the ordered chain head and count. Register before the holdout window;
historical analyses that cannot establish prospective declaration are flagged.
The ledger compares new holdout IDs and capture digests against every prior
registered exposure, including rejected and abandoned experiments. The
chronological high-water mark prevents renamed aliases from bypassing the
time/embargo restriction. Previously examined holdouts may become training
data for a new study, but can never be a fresh holdout in this registry.

guarded-release recomputes the ledger, requires the latest native seal to be
registered and free of exposure blockers, verifies matching release parties
and checkpoint chronology, and invokes the existing Wave VIII release.
Previous blocked trials need not prevent a later genuinely fresh experiment;
they still consume their prior exposure. The legacy Wave VIII commands remain
available and do not require this new ledger. The checkpoint cannot detect
unregistered or secretly run experiments; use this workflow consistently.

## Model/paper feedback

Freeze the complete ordered campaign roster and root-wise diagnostic policy
before the first campaign. For each completed paper campaign, gap-calibration
reruns the Wave X execution gap from its actual local journal and native
capture inputs, then checks an independent signed observation of the gap.
A fixed policy supplies clipping, quantile and sample requirements. Report
positive adverse discrepancies per entry contract, with upward integer
rounding, unknown-outcome lower/upper bounds in the clipped estimand, number
of observed campaigns, clipped outliers and maximum leave-one-campaign-out
upper quantile. A missing or incomplete gap is never silently dropped.
The report neither estimates a causal execution cost nor guarantees a future
tail probability. It is an input for offline, independently reviewed changes,
not automatic tuning or promotion.

## Invocation

```
python -m scorpion.apex_wave14_cli MODE --input PRIVATE.json \
  --input-sha256 SHA256 --trust TRUST.json --trust-sha256 SHA256 \
  --out NEW_PRIVATE.json
```

Modes: spool-init, spool-head, spool-append, spool-export, experiment-ledger,
guarded-release, gap-calibration. Spool modes require --spool PRIVATE.sqlite.
Gap calibration requires --journal-root PRIVATE_DIRECTORY, with explicitly
named direct .sqlite journals. The guarded-release mode accepts nested
experiment-ledger and Wave VIII release inputs. Input authority is
RESEARCH_ONLY; output creation is exclusive and private. All external
credentials, identifiers and actual evidence stay out of Git.
