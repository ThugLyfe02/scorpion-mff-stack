# Independently attested recovery campaign

The encrypted backup codec establishes artifact integrity and restores a
journal. A campaign now separately qualifies **declared, measured recovery
evidence**. It does not authorize execution, model promotion, redistribution,
retention changes, or production readiness.

## Precommitment

An external issuer creates a canonical payload with schema
`scorpion.recovery-campaign-plan.v1`, authority `RESEARCH_ONLY`,
a fresh random `nonce_sha256`, `issued_ns`, `expires_ns` (no more than
seven days), the independent `observer_key` (Ed25519 public key), and
a complete `cases` list. Sign `signing_bytes("issuer", payload)`
from the recovery module. The signed envelope is `{"payload": ...,
"signature": "..."}`. Retain its canonical SHA-256 commitment outside
the worker, along with the independently chosen issuer public key.

Every backup needs both a RECOVER and a REJECT_WRONG_CIPHERTEXT_PIN case.
Each case has these exact fields:

- mode
- backup_sha256, backup_report_sha256, seal_sha256, witness_key
- epoch_report_sha256, admission_sha256
- source_host_sha256, recovery_host_sha256 (distinct externally declared
  host identity commitments, not remote attestations)
- max_elapsed_ns (positive, at most one hour; a measured budget, not a
  cancellation deadline)

Use the prior encrypted-backup report to precommit all report digests.
Use separate issuer, observer, and epoch witness keys. The drill also
rejects overlap with capture producer and reviewer keys. Do not store
any private signing key on a capture worker. At most 32 cases (16 unique
epochs) can be evaluated. Different ciphertext copies of the same seal
cannot inflate the roster. The pair must share the exact commitments
and host identities; each may have a different precommitted time budget.

## Actual drill

Provide the exact pinned signed plan and case digest (canonical hash of
the case), external issuer key and recovery host commitment. The local
wall clock must be within the plan interval. The program verifies the
encrypted backup against the independent seal, ciphertext, witness,
epoch report and admission commitments.

- RECOVER: restore to a new private journal, then reopen the published
  SQLite file through the existing capture verifier, replay every
  admitted segment, and compare against the originally committed
  admission digest. The original sealed clock is used for replay.
- REJECT_WRONG_CIPHERTEXT_PIN: first verify the intact backup, then
  attempt actual restore to a fresh path with the deterministic wrong
  ciphertext pin. Only the expected final digest mismatch and absence
  of the destination count as the negative control success.

The local monotonic duration includes verification, restoration and
post-restore replay or rejection. It excludes remote transfer, secret
retrieval, process startup and external observation. It is not an RTO
or an enforced timeout. Use isolated supervised processes and operator
deadlines. Source and destination must be private owner-only paths;
use encrypted volumes for plaintext journals. Failure leaves existing
or partially published artifacts for an operator to investigate rather
than silently deleting them. Preflight failures or crashed processes
are missing observations, never qualifying evidence.

The CLI writes a private observation report; no signing keys are read
by the drill. Independently observe the local execution, exact report
and destination state, and attest the report by signing
`signing_bytes("observer", observation)`. Keep the signed report and
plan in a separately retained catalog. Do not rerun failures to replace
them with successes; issue a fresh plan for a later remediation campaign.

## Evaluate

The evaluator verifies the pinned plan and each observer signature,
enforces unique case IDs and exact plan/host/report commitments, and
counts all roster entries. Missing observations, wrong outcomes,
published negative controls, mismatched re-opened admission, clock
regression or late completion, and exceeded duration budgets fail their
cases. Passing requires every precommitted case. A valid signature alone
does not make an incomplete outcome pass. Both ordering and aggregation
are deterministic given the same evaluation clock.

There is no trusted time, remote host identity, proof of organizational
independence, hidden-attempt exclusion, empirical trading performance,
or recovery SLA established by this code. A dishonest observer can sign
untruthful claims. Hardware/remote attestation, independent retention,
real remote transfer, distinct approved hardware, outage/load drills,
and storage/key lifecycle evidence remain deployment requirements.
Recovery success of an old epoch does not imply current backup freshness.

## Manifest CLI

Reuse the pinned manifest interface from institutional_epoch_cli. Each
manifest requires `schema` and `authority: RESEARCH_ONLY`.

| Schema | Other exact fields |
|---|---|
| scorpion.recovery-campaign-drill-input.v1 | plan, expected_plan, issuer_key, case_sha256, archive, destination, key_file, policy, recovery_host |
| scorpion.recovery-campaign-evaluate-input.v1 | plan, expected_plan, issuer_key, observations |

The drill uses actual local clocks, not CLI as-of. Evaluation uses the
declared as-of clock and permits historical evaluation after expiry.
The key file is a path only, never raw key material in the manifest.
A CLI exit zero denotes publication of a report, not a passed campaign;
check the report's outcome/status. No live feed, external storage,
network connection, or broker orders are needed for the synthetic tests.

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_institutional_recovery_campaign.py -v
```
