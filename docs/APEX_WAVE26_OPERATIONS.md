# APEX XXVI — research dependency, challenge and invalidation

Offline research diagnostics only. No order submission, strategy promotion,
scheduling authority, or claim of economic validity.

## Protocol

The custodian seals the exact sorted campaign hashes, hypothesis graph,
challenger key roster, minimum fresh reviewer and observer key counts,
and maximum evidence age in milliseconds. Use an
`apex-dependency-protocol` CUSTODIAN claim over `stable_hash(protocol)`
before any included campaign seal. Each hypothesis names a unique identity,
sorted hypothesis dependencies, sorted exact experiment hashes and positive
declared repair units. The graph must be acyclic. Experiments are identified
by `stable_hash((mode, input_sha256))`, not task labels or strategy names.

Pass the full roster of verified Wave XVI campaign bundles (no selective
omission). The audit builds the signed research memory DAG and binds both its
report hash and an exact set of terminal signed-anchor hashes. Repeated
identical inputs are collapsed; a cycle may emerge across individually valid
campaigns, so cyclic experiments and their downstream nodes are quarantined.

A challenge requires an `apex-dependency-challenge` RESEARCHER claim over
`stable_hash((protocol_hash, challenge))`. The challenge names the hypothesis,
memory hash, anchor-set hash, evidence hash and disposition
(`DECLARED_SUPPORT`, `REFUTED`, or `INCONCLUSIVE`). Every declared challenger
must provide a fresh, matching challenge for every hypothesis. Challenger
public keys may not match any campaign custodian, reviewer or observer.
Missing, stale, contradictory, or inconclusive evidence remains flagged;
duplicate or foreign challenges fail validation.

## Outputs and interpretation

* Exact-input conflict, declared rejection, insufficient fresh reviewer or
  observer keys, and cycles block experiment review. Blockers propagate to
  dependent experiments and hypotheses; unknown experiments also block.
* A revised anchor invalidates older challenges even when its summarized
  research memory looks identical.
* Each root blocker includes all affected hypotheses. The repair frontier
  sorts deduplicated causes by affected hypotheses per minimum declared
  work unit among affected hypotheses. This is a descriptive proxy, not an
  estimate of repair time, economic impact, or an automated scheduler.
* `DECLARED_EVIDENCE_REVIEWED` is not validated alpha, approval, or proof of
  independent replication. Distinct keys are not proof of organizational
  independence; timestamps are signed declarations, not trusted clocks.
  Raw experiment outputs and challenge evidence bodies are not independently
  reconstructed by this audit. Exact-input identity also does not establish
  statistical independence or semantic equivalence across different inputs.

## CLI

```bash
PYTHONPATH=src python -m scorpion.apex_wave26_cli \
  --input protocol.json --input-sha256 INPUT_SHA256 \
  --trust trust.json --trust-sha256 TRUST_SHA256 \
  --out dependency-report.json
```

The input JSON contains authority RESEARCH_ONLY, protocol, seal, campaigns
(Wave XVI bundle schema), and challenges (challenge/claim pairs). The trust
registry follows prior APEX conventions. Inputs are bounded and hash-pinned;
output creation is exclusive and fsynced.

## Research worker extension

Wave XV's fixed offline worker now accepts `forecast-calibration` (Wave XXI)
and `capture-replication` (Wave XXII). Include the historical integer
`as_of_ms` in both hashed task inputs; replay produces a deterministic output
for the same bytes and trust registry. This timestamp is not a current clock
or source-freshness attestation. The dependency audit itself remains outside
the autonomous task allowlist; it consumes independently furnished signed
campaign evidence and challenges.
