# HIVE paper lifecycle audit — synthetic qualification

This independent offline checker is an addition to, not a replacement for,
the existing paper-ledger or broker reconciliation. It has no I/O, broker
credentials, Discord integration, live order path or activation authority.

## Contract

Supply a bounded, frozen synthetic intent roster, receipt-sequenced events and
a separately prepared synthetic terminal snapshot. The checker consumes the
transcript in supplied order. It does not sort away gaps or assume a cancel
request implies cancellation. Partial fills while cancellation is pending
remain visible. Unknown orders, conflicting event IDs, new terminal-state
events, overfills and unresolved orders block the result. Exact repeated events
with the same identity and payload are counted separately, not double-counted
as fills. Snapshot roster, quantities and terminal states must match exactly.

The deterministic SHA-256 digest covers the complete input, including an
unprocessed tail after a failure. This is an input identifier, not a signature
or proof of external origin. MATCHED_SYNTHETIC is not broker evidence, a live
activation certificate, a profitability result or permission to place orders.

## Fault coverage

Run from a checked-out repository:

    PYTHONPATH=src python -m unittest discover -s tests -p test_hive_paper_audit.py -v

The tests cover all 24 permutations of a four-event cancellation race, exact
retries, conflicting retries, gaps, late terminal events, overfills, unknown
orders, failed reconciliation, full fill during pending cancellation,
malformed quantities, and deterministic evidence binding.

## Next evidence gate

Only an operator-approved paper campaign with independently authenticated
source and broker evidence can establish external behavior. This module does
not claim authenticity, market coverage, exchange ordering, fill prices,
fees, portfolio exposure or real execution readiness. Do not turn a synthetic
match into an automatic paper or live order.
