# Receipt-level historical knowledge bridge and longitudinal observatory

The existing Stock Finder observation delta protocol is unchanged. A second
authenticated stream transfers capture receipts, including an explicitly empty
session, artifact inventory and revision membership. This distinguishes a
zero supplied outcome day from missing historical data. A receipt is not
evidence of exchange-wide completeness or a prospective market opportunity.

The publisher first waits for the observation-chain acknowledgement that
covers the receipt's referenced position. The receipt's own immutable chain
has a separate cursor, transport role and acknowledgement. MFF independently
reconstructs the original Stock Finder record commitments from admitted
historical observations, verifies exact source positions and each member's
session, and checks that every referenced source anchor is correct. This
includes a capture anchor **inside** a previously accepted observation batch.
Every receipt and its checkpoint are committed in a single transaction before
the consumer acknowledges it. Duplicate replays do not create opportunities.

## Backward-compatible source index restoration

New observation deltas commit a compact source-position index next to their
existing checkpoint. For older admitted deltas with no index, the consumer
can recover one exact index per poll using the original authenticated delta
file. It verifies that the batch corresponds to the already accepted
checkpoint. Preserve the original delta spool archive. If the file is missing,
the consumer reports WAITING_FOR_ARCHIVED_DELTA and does not acknowledge a
receipt it cannot substantiate. Do not invent receipt membership from symbols
or dates.

Enable the `--capture-receipts` option on both existing publisher/consumer
service commands only after deploying both compatible revisions. The updated
service templates include this option. Existing observation-only deployments
remain compatible until the new option is enabled. No new network endpoints,
secrets, raw messages or trading permissions are introduced; use the existing
operator-approved HMAC key and transport. A party holding that shared key
can authenticate transport, so it is not independently controlled public-key
attestation; use the separate Ed25519 witness for the evidence-lake continuity
claim. Receipt source-artifact hashes are historical provenance, not proof
that the supplied artifacts cover every market event.

## Observatory

Each evidence-room publication now includes a versioned research observatory.
It compares only nonoverlapping, fixed-deadline settled campaigns whose exact
producer policy, verifier, requirements, signal and quote acquisition scope,
and timing tolerances match. Retrospective operator-selected certificates
are not observations. A code or source-scope change starts a different
comparison cohort rather than fabricating a continuous series.

For a directional paired Brier-score improvement with n eligible observations
and m missing outcomes, the range is:

* lower = (sum of observed improvements - 0.75*m)/n
* upper = (sum of observed improvements + 0.25*m)/n

The range describes missing-outcome uncertainty under bounded losses, **not
a statistical confidence interval, return, causal estimate or guaranteed alpha**.
The monitor checks the exact registered policies, denominator arithmetic,
reported lower bound and fixed CROSS 100ms/250ms model coverage. Acquisition
or execution coverage loss is reviewed first, before a change is described
as comparator deterioration. If the prior lower bound exceeds the current
upper bound by the versioned threshold with acquisition gates intact, the
report flags comparator deterioration for review. Calendar/regime differences
can still confound comparisons. No self-promotion, changes to risk/market
authorization or automated orders.

The evidence room shows verified capture-receipt sessions separately from
historical symbol-days, including empty supplied sessions and missing artifact
states. All summaries omit the original symbols and private messages.
