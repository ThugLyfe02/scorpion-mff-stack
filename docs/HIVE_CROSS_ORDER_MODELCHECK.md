# Cross-order synthetic model and failure replay

This lane extends the single-order language checker to the product of two
independent valid languages. Quantities are one or two units each. All
6,130 order-preserving shuffles of valid histories (including incomplete
prefixes) are checked. Additional variants reverse input/snapshot roster
order, insert an exact retry, reuse a global event ID on the other order,
and for completed histories remove or falsify a snapshot observation.

The fixed domain totals 31,864 cases. The full deterministic transcript
is hashed, all discrepancies counted, and up to 16 complete counterexample
records retained, each with a canonical case digest. Tests intentionally
inject false acceptance of conflicts and snapshot mismatches, and suppress
retry accounting. All three changes are detected.

For a retained counterexample, extract one entry of `failure_witnesses`
into a private JSON file, then run:

```sh
PYTHONPATH=src python -m scorpion.hive_cross_order_modelcheck --witness witness.json
```

The reviewer matches the full case against the frozen generated domain,
reconstructs the expected state and runs the current implementation. A
rewritten case with a regenerated hash cannot introduce an arbitrary
expectation. The archived actual result is untrusted; replay does not
authenticate whether the historical failure happened. The witness can
be retained outside CI for future regression review; no persistent
external archive is provisioned by this change.

HIVE Fastlane executes and retains the complete report (30-day CI artifact
retention). This is exhaustive only within the two-order valid-language
shuffle domain and enumerated variants. It is not a proof for concurrent
database transactions, arbitrary malformed histories, account exposure,
broker connectivity, or market behavior. No external data, orders or
production state are involved.
