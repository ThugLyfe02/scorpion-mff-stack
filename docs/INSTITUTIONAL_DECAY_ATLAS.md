# Institutional predictive-decay and blind-spot atlas

This is a research-only derived surveillance layer over the existing one-shot
ensemble journal. It does not add a second independent sample or trade evidence.
It uses original forecast/outcome records already consumed by that journal.

## Operator lifecycle

1. Register `scorpion.ensemble-decay-policy.v1` via institutional memory CLI.
   Fields: `authority=RESEARCH_ONLY`, `claim_sha256`, `frozen_ns`,
   `reference_pins` (2–8 latest consecutive ensemble plan digests),
   `slot_ns`, `slot_count` (2–16), `minimum_groups_per_bucket` (at least 5),
   `maximum_gain_decline_ppm`, and `max_reference_age_ns`.
2. The reference must be the latest consecutive declared campaigns at freeze,
   each finalized, fresh, and meeting ensemble thresholds. The reference size
   is declared by the operator; that is not independent validation of the chosen
   reference window. Store externally the new journal head and policy digest.
3. Each future slot is (freeze + i*slot duration, freeze + (i+1)*slot duration].
   Exactly one campaign of the same locked ensemble claim must be registered
   with its declared freeze inside each slot and finalized by its end.
   Campaigns frozen exactly at the policy clock are forbidden. Missing,
   multiply registered, incomplete or late cohorts cannot be replaced by a
   different successful cohort. No post-hoc slot boundary changes. Overlapping
   policies for the same claim are rejected.
4. Run `scorpion.ensemble-decay-atlas-input.v1` with research authority and
   `policy_sha256`, the expected journal head and as-of clock. This is read-only;
   it deterministically reconstructs the reference and all elapsed slots from
   already admitted original evidence. Future slots are not scored.
5. Review latched degradation, group cofailure and blind-spot diagnostics.
   A later good slot does not erase a preceding alarm. A new monitor does not
   delete the old monitor. No result grants spending, training, promotion, or
   execution authority.

## Scoring and half-gain observation

Use the frozen ensemble probability or its neutral abstention. The baseline
also uses neutral substitution for missing forecasts. Each case receives weight
1/(number of leakage groups * cases within its leakage group). The baseline
Brier loss minus ensemble Brier loss is relative gain. Reference gain averages
the fixed reference cohorts equally. Each slot reports the exact decline from
reference. If reference gain is positive, report the first observed slot whose
gain is at most half the reference. A missing earlier slot invalidates the
complete-prefix indicator; no continuous-time half-life, interpolation, or
probabilistic survival estimate is made.

## Blind-spot accounting

Each case belongs to one mutually exclusive bucket: missing baseline
(precedence for diagnostic attribution only), missing member, disagreement,
or accepted. The actual ensemble decision is unchanged by the classification.
Mass and weighted gain contributions sum exactly to one and the total paired
gain, respectively. The atlas distinguishes baseline loss change from ensemble
loss change. It also computes a symmetric two-term accounting decomposition
where both periods have supported observations:

* composition effect: (current mass - reference mass) times average conditional gain;
* within-bucket effect: (current conditional gain - reference conditional gain)
  times average mass.

These reconcile exactly to aggregate relative-gain change. If an occupied
bucket has no common support or fewer than the specified groups, the aggregate
decomposition is null, while the exact raw bucket contributions remain visible.
The reference support threshold applies to every reference cohort in which the
bucket occurs. Adverse bucket contributions are ranked for review without
claiming expected dollar value. Group cofailure reports overlap of constituent
underperformance relative to baseline, not independence or causal connection.

## Boundaries

All timestamps, source identity and data class are declared, not externally
verified by this module. This is exact arithmetic on forecast losses, not P&L,
execution regret, causal inference, or market replay. The absence of a threshold
breach is not evidence of statistical significance or a production release
decision. A missed slot is still missed even if finalized afterwards; the
journal's monotonic clock and prior policy constrain history inside this
database, not an independently trusted timestamp or a malicious second database.
