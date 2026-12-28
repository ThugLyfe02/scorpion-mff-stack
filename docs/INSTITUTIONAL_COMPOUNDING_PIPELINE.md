# Institutional compounding pipeline

Private research only. No order authority, training authority, public API, market
data redistribution, trusted timestamps, or performance certification. This
campaign integrates previously isolated primitives, rather than introducing
another independent execution engine.

## Operator workflow

1. Use the existing dual-attested capture spool and independently retained
   checkpoint. Do not infer a checkpoint from the capture database itself.
2. Construct a private canonical JSON manifest, pin its SHA-256 outside the
   worker, then invoke:

       python -m scorpion.institutional_compounding_cli \
         --manifest private-input.json --manifest-sha256 HEX \
         --as-of-ns NS --out new-private-output.json

   Input must be owner-only, regular, bounded canonical JSON. Reports use
   no-clobber private atomic publication. An existing output is not overwritten.
   The command is deliberately offline; there is no execution client.
3. For capture-derived DNA add --archive PRIVATE_DB --expected-head HEX to
   append the complete derivation receipt to the existing institutional asset
   journal. Initialize that journal using institutional_intelligence_cli.
   The receipt binds the capture policy, externally pinned capture checkpoint,
   capture admission report and analysis recipe. A publication failure after
   append is recovered via journal export and independent checkpoint review,
   never by reevaluating the same evidence. The existing neighbor lookup includes
   these wrapped reports. No named identity is attributed to anonymous prints.
4. The capture-health report checks configured staleness, review delays,
   quote coverage, contradictory event-time quotes and capacity. A warning
   identifies a quality symptom, not manipulation or a particular actor.
5. For twin calibration, freeze the full order/scenario roster and separately
   retain the plan digest before the campaign. Distinct supervisor and observer
   keys sign the plan and complete terminal-order evidence; the operator pins
   both public keys and the paper account digest. Orders must match the declared
   client ID digest, instrument, side, quantity and simulated arrival.
   The observer must independently reconcile the account, then report terminal
   orders and remaining positions/working orders. The existing broker-side
   paper worker qualification remains authoritative for actual runtime readiness.
   Calibration is a private diagnostic on signed declarations, not proof that
   an observation came from the broker. Only complete comparable cohorts with
   at least five cases receive aggregate errors. Rejected/not-dispatched/missing
   observations are not silently assigned zero fills. A displayed queue sensitivity
   range is not a physical fill guarantee. The plan cannot select only fills.
6. Freeze the alpha-surveillance roster, reference/cohort split, baseline,
   candidate and thresholds before evaluation. Recompute benchmark Brier scores
   from original observations, including neutral abstentions. Nonoverlapping
   horizons, disjoint source identities and unique leakage groups are mandatory.
   Incomplete evidence cannot clear a previously triggered alarm across the
   supplied history. The caller must retain the frozen roster and history;
   changing the policy pin creates a different campaign. There is no stateful,
   autonomous promotion, trading permission or significance claim.
7. Use the existing research-resource meter signatures with the velocity
   schema to recompute gain per declared incremental CPU/cost.

## Manifest schemas

Each manifest has authority RESEARCH_ONLY and one schema. Exact fields are
enforced in institutional_compounding_cli.execute:

- scorpion.capture-atlas-input.v1: capture, windows, venue_map, quote_age_ns,
  report_delay_ns.
- scorpion.capture-twin-input.v1: capture, scenario.
- scorpion.capture-health-input.v1: capture, health_policy, health_pin.
- scorpion.twin-calibration-input.v1: captures, plan, observation, plan_pin,
  supervisor_key, observer_key, account_pin.
- scorpion.alpha-surveillance-input.v1: policy, policy_pin, cohorts.
- scorpion.research-velocity-input.v1: cohorts, baseline, candidate, meter_key,
  target_definition.

Capture objects have journal, policy, policy_pin, external_head. Paths are
trusted private operator inputs; this CLI is not a network endpoint or a way
for arbitrary tenants to choose file paths. See synthetic integration tests for
complete example envelopes. Signatures and source data class are declarations,
not independent verification of vendor authenticity or commercial entitlements.

## Timing and limits

Capture-derived research admits information no earlier than the later of the
declared receipt and review timestamp. Late reviews can make a historical
window unobservable, and co-admitted conflicting revisions remain ambiguous.
This is intentionally conservative; processing-time signatures are not an
independent trusted clock. No claim of production throughput is made. Replay
uses a single verified snapshot per capture source and imposes aggregate workload
limits for calibration. Profiling directed at the actual entitled production feed
must precede native migration.

## Commercial readiness

The existing offline market tenant gateway and signed licensing scope remain
separate from these private reports. Do not expose raw market records, per-case
identities, journal heads or signed broker observations. Actual external hosting,
client authentication, billing, legal data rights and release review are not
established by these changes. No new vendor purchase or order is triggered.
