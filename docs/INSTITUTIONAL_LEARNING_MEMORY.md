# Institutional learning memory and asset catalog

This extension uses the existing private, externally checkpointed institutional
asset journal. It does not introduce an execution channel, train a model, certify
performance, or publish data. All declared clocks and signatures retain their
existing trust limitations.

## Research failure memory

Register a learning plan (scorpion.institutional-learning-plan.v1) containing
a frozen two-model institutional benchmark, opaque context digest, candidate
revision, minimum paired Brier gain and coverage in ppm, and cooldown in
nanoseconds. Its claim identity is derived from the baseline, candidate,
target, context, and data class. The first registration fixes thresholds and
cooldown for that identity. The same declared claim cannot register while an
earlier plan is pending, or until the latest result's cooldown expires.
Revalidation needs fresh nonoverlapping cases, source evidence and all existing
benchmark leakage constraints. Different digest aliases may evade semantic
matching; no semantic-equivalence guarantee is asserted.

Finalize using scorpion.learning-finalize-input.v1 with learning_plan_sha256
and evidence (forecasts, outcomes). The CLI recomputes the benchmark and stores
the original bounded evidence. The journal independently recomputes it again at
append and every replay. A raw benchmark result cannot finalize a registered
learning campaign. Incomplete, low-coverage and missed-gain experiments
consume their declared cohort just as threshold-met experiments do. The
classification is a frozen diagnostic, not statistical falsification or support.

Query with scorpion.learning-claim-status-input.v1, proposed: learning plan.
This is a private planning diagnostic; CAS journal admission still enforces
all constraints.

## Execution memory

Register a scorpion.execution-memory-plan.v1 with a signed calibration plan,
its payload digest (plan_pin), three distinct pinned public keys (supervisor_key,
observer_key, archive_reviewer_key), account_pin, and model_revision_sha256.
The supervisor signs the original frozen roster; the observer signs terminal
paper order evidence; a separate archive reviewer signs archive_signing_bytes
over the report digest, memory plan digest, review timestamp and admission
decision. No private keys enter the worker.

Create the calibration report with the existing institutional_compounding_cli
against independently checkpointed captures. The reviewer must inspect its
source and sign the exact complete report. Finalize with
scorpion.execution-memory-finalize-input.v1 (memory_plan_sha256, observation,
captures, calibration_as_of_ns, archive_review, archive_signature). The memory
CLI recomputes the report from the original captures and registered plan
before admission. Journal replay checks both declared source signatures,
archive review signature, roster, case and order identities, terminal statuses,
limit constraints, observed quantities, sensitivity arithmetic, completeness,
and source reuse. It cannot prove external broker authenticity or replay the
vendor feed independently; the standalone append API is for trusted operators.

Registration reserves chronological case intervals and client order identities.
Finalization includes incomplete cohorts and cannot be repeated. The archive
rejects reuse of broker observations or evidence source IDs across campaigns.
The shared interval registry conservatively rejects reuse across different
research asset classes; this avoids double counting but may reject legitimate
linked analyses. Read-only derived features can be produced without archive
admission. If the operator needs a new distinct campaign, declare fresh evidence
and retain independent checkpoints.

Query scorpion.execution-profile-input.v1 with exact model_revision_sha256,
account_pin, data_class. The profile reports equal-cohort error only with
at least three complete cohorts and no unresolved/incomplete registered cohorts
in the scope. It never presents paper observations as live market executions.
The model-revision digest is an operator declaration; it is not independently
verified build provenance.

## Catalog

scorpion.asset-catalog-input.v1 returns private inventory of verified journal
coverage, separating synthetic, declared historical/prospective and declared
external paper classes. Small coverage cells are suppressed. No raw quotes,
order identifiers, or hypotheses are copied into the catalog. Its journal head
and counts are still confidential. This is not a commercial release endpoint,
differential privacy certificate, valuation, or evidence of alpha.
Actual commercialization requires independent licensing and tenant review.

## CLI

Initialize with the existing institutional_intelligence_cli init; then invoke:

    python -m scorpion.institutional_memory_cli \
      --journal PRIVATE_DB --expected-head EXTERNAL_HEX \
      --manifest PRIVATE_CANONICAL_JSON --manifest-sha256 HEX \
      --as-of-ns NS --out NEW_PRIVATE_JSON

Registration requires the declared freeze clock equal the operator-supplied
as-of clock; this does not prove trusted time. The CLI has bounded private
inputs and atomic no-clobber outputs. On append followed by publication failure,
retain the returned head and use journal export after independent review.
Never repeat the same experiment to recover a missing artifact. See tests for
full example envelopes and adversarial cases. The archive is a bounded
low-rate research registry, not a market tick or public data store.
