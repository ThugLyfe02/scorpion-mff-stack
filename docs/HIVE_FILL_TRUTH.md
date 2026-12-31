# Frozen-roster paper fill truth

This offline reviewer reconciles two separately **declared** observations
of a fixed campaign. It is not a broker adapter, dispatch gate, or proof
that either observer is independent. It is a prerequisite for research,
not permission to train, promote or trade.

* Freeze exact intent roster and account pin before observations; include
  instrument, side, whole quantity, reference and limit prices, decision
  timestamp and fill deadline.
* Require every order in both terminal rosters, including rejected,
  cancelled or expired zero-fill orders; every fill must bind to the
  correct order, instrument and side, with a unique fill ID.
* Require exact fill and terminal agreement, including event times,
  cumulative filled units and status. Refuse duplicate or omitted rows,
  unexpected orders, exceeded limits, late fills and invalid totals.
* Match the two declared account pins and source labels. These labels
  and content pins do not authenticate the account, provenance, source
  independence, or the claimed time the plan was frozen.
* Emit separate equity/standard-option economic diagnostics, exact
  reference notional and signed price difference (positive adverse,
  negative favorable), partial/full/zero-fill counts and maximum
  decision-to-fill duration. No broker fees, financing, market impact,
  unfilled opportunity cost, or return estimates are inferred.

## Running with supplied observations

```sh
PYTHONPATH=src python -m scorpion.hive_fill_truth review \
  --plan /private/plan.json --plan-pin "$PLAN_SHA256" \
  --native /private/native.json --native-pin "$NATIVE_SHA256" \
  --independent /private/independent.json --independent-pin "$INDEPENDENT_SHA256"
```

See the dataclasses and tests for exact JSON fields. Pins are SHA-256
of canonical JSON, not arbitrary file bytes; retain pins independently.
The two source labels are NATIVE and INDEPENDENT. All timestamps are
integer epoch nanoseconds; prices are integer micro-USD per share,
and quantities whole units. Standard options use a *declared* multiplier
of 100; adjusted contracts, multi-leg orders, futures, market orders,
exercise, assignment, and fractional units are not supported. Separate
position/risk reconciliation is mandatory. Zero-fill evidence returns
a nonzero CLI status; it does not qualify execution learning.

Fastlane exercises 12 valid observation permutations and five corruptions,
plus targeted regression checks. The new synthetic report is retained
separately in the workflow artifact. The existing v2 release capsule
roster remains unchanged for backwards compatibility; the new report
is not yet covered by that capsule.

Keep raw inputs private, use only authorized broker observations, and
never upload raw account data to public CI. No data from the connected
paper account has been written to this repository.
