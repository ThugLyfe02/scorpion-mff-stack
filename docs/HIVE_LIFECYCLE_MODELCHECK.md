# Bounded exhaustive lifecycle model check

The existing generated regression matrix samples interleaved multi-order
histories. This separate oracle constructs a finite valid language from
positive fill compositions, optional cancellation placement, rejection and
terminal completion. It does not call the audit implementation to derive
expected outcomes.

The checker enumerates every word of length zero through five over seven
symbols (accept, reject, cancellation request/confirmation, fill one/two/
three units) for one synthetic order of quantity one and two. For each
word it independently identifies the earliest invalid prefix, expected
reason and last valid state, then compares the actual audit's reason,
disposition, processed count, filled quantity, state and authority.

The complete fixed domain has 39,216 histories, including 13 matched and
39,203 blocked histories. The fixed complete transcript digest is tested.
On a mismatch the report retains up to 16 deterministic counterexamples
and counts **all** mismatches. A mutation test intentionally changes the
audit result to a false acceptance to verify that the checker detects it.

HIVE Fastlane now executes and archives the report separately, even if an
earlier step fails. This is negative knowledge for the declared synthetic
domain, not a production incident archive, an exhaustive proof for unbounded
histories, evidence of market fills, or a certification of the live broker
state machine. Duplicate IDs, foreign orders and cross-order races remain
covered by the other existing tests, not by this single-order language.

Run locally:
```sh
PYTHONPATH=src python -m scorpion.hive_lifecycle_modelcheck
```
