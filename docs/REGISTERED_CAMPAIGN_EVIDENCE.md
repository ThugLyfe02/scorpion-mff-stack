# Registered, deadline-sealed research assets

This change extends the existing prospective research worker; it does not change
the order runtime, grant brokerage authority, or claim that a provider has been
connected. An observed connection pulse is local liveness, not full market or
Discord delivery completeness. The original `certify` command remains a
retrospective operator-selected-window diagnostic, **not** a prospective certificate.

## What is accumulated on an idle market day?

* An armed signal journal records successful caught-up reads even when no signal
  arrives. Full pages do not establish caught-up liveness until drained.
* The quote recorder persists bounded pulses when real SDK heartbeat/quote frames
  are processed. Missing pulses, session restart, scope mismatch, and in-window
  interruptions are explicit gaps; no quote arrival is invented.
* Each predeclared window ultimately produces a permanent dataset/comparison
  report even if it has zero eligible signals or fails every gate.
* Every eligible signal is the denominator of all 35 modeled execution cells
  and 30 adjacent latency comparisons. Missing/unsupported outcomes remain
  unknown rather than zero. Known observations carry modeled round-trip costs,
  displayed quantity and adverse-side exit depth. Session-balanced estimates,
  worst/best session and leave-one-session-out ranges expose concentration.
  These are descriptive sensitivities, not causal millisecond values or
  confidence intervals. Passive queue probability is not inferred.
* The daily evidence-room summary includes counts by provenance, source hashes,
  UTC acquisition day, historical stock symbol-day counts and registered
  evidence status. Retrospective certificates are enumerated separately.
  No external P&L, confidence interval, or data-delivery completeness claim.

## Operator workflow (research only)

Start from the existing approved configuration and new versioned research
environment in COMPOUND_PROSPECTIVE_DEPLOYMENT.md. Set the research policy's
`code_hash` using the installed `scorpion-compound-ops code-fingerprint`.
Choose exact contract scope and authorized sources. Keep the pinned verifier
installation available for the full campaign. Changing the code requires a new
pipeline or retaining the old verifier for its already registered windows.

Create a JSON list of ordered nonoverlapping ISO 8601 pairs of **expected
observation windows** (timezone mandatory; use the actual trading calendar,
including holidays and early closes). Example structure, not a recommended or
registered calendar:

```json
[
  ["2030-01-02T09:30:00-05:00", "2030-01-02T16:00:00-05:00"],
  ["2030-01-03T09:30:00-05:00", "2030-01-03T16:00:00-05:00"]
]
```

Register before the first window and before any outcomes. The outer interval
includes all observed source signals; unexpected signals outside the declared
observation schedule are counted and fail coverage rather than being dropped.

```sh
scorpion-compound-ops register --config /etc/scorpion-research/campaign.json \
  --lake /var/lib/scorpion-research/evidence.sqlite --calendar /etc/scorpion-research/calendar.json \
  --start "$START" --end "$END"
```

Registration commits requirements, horizon, receipt deadline, post-horizon
processing allowance, exact acquisition scope hashes, and the verifier's
installed source fingerprint. Overlapping registrations of the same signal
source are refused even if the pipeline label differs. No retrospective start
or threshold changes. Protect the database and retain a copy of the registration
anchor in an independently controlled system; a same-host hash chain cannot
prove when a result existed to a third party.

After fixed cutoff, automatically run the supplied
`scorpion-research-settle.timer`/service (15-minute persistent schedule).
Enable only on the approved dedicated host with the existing evidence paths
and service identity. Alternatively run:

```sh
scorpion-compound-ops settle-due --lake /var/lib/scorpion-research/evidence.sqlite
scorpion-compound-ops settle --lake /var/lib/scorpion-research/evidence.sqlite \
  --registration "$REGISTRATION_ID"
```

A serialized seal freezes all evidence at the registered cutoff regardless of
actual scheduler delay. Any missing score/late repair stays missing. A retry
reproduces the same result; a corrupt or incompatible verifier fails loudly and
does not emit a successful certificate. A sealed but unsettled registration is
visible and requires operator investigation. A malicious host administrator could
rebuild local history; keep independently controlled nonempty anchors and
verified backup bytes. An external timestamp/signature service is not configured.

The existing daily backup service also emits a content-addressed evidence-room
inventory. For an independently retained anchor:

```sh
scorpion-compound-ops evidence-room \
  --lake /var/lib/scorpion-research/evidence.sqlite \
  --destination /var/lib/scorpion-research/evidence-room \
  --anchor-seq "$RETAINED_SEQ" --anchor-hash "$RETAINED_HEAD"
```

Investor/partner sharing requires human review of access rights and data/vendor
licensing. The report's scope explicitly excludes a verified broker P&L claim.
No report or status grants execution or promotion authority. The campaign is
an evidence qualification system, not a substitute for independently controlled
paper, risk, statistical validation, market-data rights or authorization.

## Failure contracts exercised in CI

Late registration, overlapping simultaneous registrations, premature
settlement, late job output, fabricated grid duplicates, quote-source mismatch,
missing pulses, zero signals, unexpected signals outside declared calendar,
historical signals, different verifier version, determinism after additional
events, real idle runtime checkpoints, quote-session heartbeat handling, and
immutable evidence-room publication. Tests use isolated synthetic fixtures, not
live market or brokerage data.
