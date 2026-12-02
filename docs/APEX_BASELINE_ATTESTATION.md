# APEX baseline attestation

**Scope:** additive paper-assurance integration on
`hardening/paper-assurance-lab-v1`, reviewed on December 2, 2026. This is an
engineering record of source identity and bounded differential checks. It does
not attest independent deployment custody, authenticated broker operation,
economic edge, or production readiness.

## Reconciled source lineage

| Source | Exact commit | Role in this integration |
| --- | --- | --- |
| [PR #16](https://github.com/ThugLyfe02/scorpion-mff-stack/pull/16) | `6bb2c7574f907fa4768076179054239c823983ec` | Preserved economic-evidence and recovery baseline |
| [PR #17](https://github.com/ThugLyfe02/scorpion-mff-stack/pull/17) | `56da2db876edc3399082ec26923e39eac12616fa` | Published parent used for the new integration branch |
| Preserved local prototype | `c7f4f58d9a6626178db1cf17d03c079f8e596254` | Local preservation commit, directly parented by PR #16; selected capabilities integrated additively |

Git ancestry confirms that the PR #16 commit is an ancestor of the PR #17
commit. The new integration branch was created from the exact PR #17 head above.
The local prototype was preserved separately before integration; it was **not**
the published PR #17 implementation and is not represented as a remote release.
The integration combines stronger prototype components with the published
changes, including PR #17's audit-failure shutdown protection. It does not
replace or rewrite either earlier PR's history.

At this baseline check, the candidate consisted of the integration working tree
based on `56da2db…`. The final publication SHA and its CI evidence must be read
from the new PR's exact head and workflow run. An earlier green head, local
prototype test count, or this differential record is not evidence that a later
published head passed CI.

## Frozen rules and core identity

The complete `live/RULES.lock.md` file is byte-identical between the published
baseline and the integration working tree. The canonical forward-rule block
still matches `FORWARD_RULES_SHA256` and is loaded through the existing parser.

| Identity | SHA-256 |
| --- | --- |
| Canonical forward rules | `870b699f93e2b55532b117317ba72f5667055338a0c0e731d61f05f5b5b64324` |
| Entire `live/RULES.lock.md` file | `5ad7aeb1c43acba030e66cd5167214e6b1b28b8eaf9b9f8f23ca0864cc8712b1` |

These core files were also byte-identical. Their exact identities were computed
independently in the baseline extraction and the candidate process:

| File under `src/scorpion/` | SHA-256 |
| --- | --- |
| `config.py` | `6452bf336a109399aa7e6617df03a8207d260280fd22389d8aa2d3340e5e26f0` |
| `parser.py` | `82447eed5ab1fccffa9a9e10bff31cef8ca2351737260897d6592b70f16bcdfa` |
| `reducer.py` | `40db89407ea2262c33f47b5495fd137c9ec454c1c6012089ec5209a8faa235b2` |
| `replay.py` | `c447114c5787d266476c3a54aa1cf4392a5ba25cb35f0afc9b9d00bd0f34c7f7` |
| `semantic_replay.py` | `20dd5bf4873fbff627502f63df1f4e0e015caf73642326da7f120c7d5270db88` |
| `execution_model.py` | `48ffc6c3a283d17d6345d0082b0b624198d7054c18b2b9b606ebdf0c42ba8798` |
| `fill_logger.py` | `cdfdbb1c4acfdf426ab9e5cb39692e462d83bd735143aa6bde07a35e5169a614` |

The new runtime safety behavior is intentionally different where documented:
stream opt-in now fences unreconciled observations, the active writer can
provide immutable durable deltas, and real paper transport requires a verified
SQLite release. Core strategy-rule identity and golden replay behavior remain
unchanged.

## Independent-process differential replay

The baseline was extracted with `git archive` from the exact PR #17 SHA into a
fresh temporary directory. It was not imported from the installed editable
checkout. Each comparison ran in a separate Python process with that tree's
`src` first on `sys.path`, with bytecode writes disabled. Each process verified
that `scorpion.config.__file__` belonged to its intended source tree. The
candidate used the same interpreter and the current integration source.

### Forward replay golden

Both processes ran `scorpion.exec_cli.replay_csv` against their own unchanged
`tests/fixtures/replay_fixture.json`. This fixture contains 16 calls, six symbols
and 4,800 bars. Both produced **15 CSV rows / 7,485 bytes**, byte-identical to
each other and to the checked-in `replay_golden.csv`.

| Artifact | SHA-256 |
| --- | --- |
| Input forward-replay fixture | `1fde9f4799980f911ac1ece65b42b5deca103162aba19ea1b841f1fb303e8b2c` |
| Produced CSV in both processes | `17199c5f7325838ac85b180c165f40d5a47665922b9f01e7322949c390c1cbdd` |

This is a regression check of the existing modeled replay. It does not turn bar
fixtures or modeled fills into authentic tick-level execution evidence.

### Parser and semantic replay golden

Each process parsed all 15 rows of `tests/fixtures/mff_golden.json` using parser
version `v4`. Synthetic messages used the repository's Options King channel and
guild, author `synthetic-author`, message IDs `1` through `15`, and source/receive
times beginning at `2026-09-08T14:00:00+00:00`, increasing by one second per row.
Every parsed kind matched the corpus's expected kind.

The normalized events were passed through `replay` and `replay_snapshot`.
Both implementations produced the same 13 effect signatures, including their
multiplicity, the same two pending-entry positions, and no book-invariant
violations. No effect additions, removals, position changes or state-fingerprint
changes were observed in this comparison.

| Identity | SHA-256 |
| --- | --- |
| Parser golden fixture | `e0ea0eb38131dfb959554c6f26d13d2a712c48ef0fba14e65a684db357def5ea` |
| Normalized event sequence | `60e5a5e457e5853cf349e6679685be4016939e2ae1041fc9cfae82c7da56fab1` |
| Semantic snapshot | `08230f62f85cf5ba647b110767076e8e5d26c98406e3f5bea5c4be2d0a4604f1` |
| Semantic book state | `8e006aec836299b3915a7bcf21cfc3c282e4aff1bed978a5b9c985abf59846d7` |
| Operational book state | `d9ea87b74fa3da3fc5ba17271c9e98bf99727c46863ea569253a256b4df32dee` |

### Duplicate and halt sentinel

A separate four-event synthetic sequence used explicit `ReplayOrder.INPUT`:
the first golden entry, an exact duplicate, a STOP event one minute later, and
another entry one minute after STOP. Both implementations retained three unique
event identities, produced exactly one entry effect before STOP, ended halted,
and produced a REVIEW rather than an open effect for the post-STOP event. Both
had no invariant violations and the same semantic state:

`4fad6518598523316cd00e3acae42ecca15bbb9b6649f52050d84017e114f166`

This sentinel checks deterministic duplicate suppression and halt behavior in
the reducer. It does not certify cancellation or recovery against a broker.
Those cases have separate synthetic lifecycle tests and the
[runtime laboratory](PAPER_RUNTIME_LAB.md).

## Runtime and storage boundary

The local differential process used **CPython 3.13.5** with **SQLite 3.46.1**.
`paper_storage_runtime()` reported:

```json
{
  "sqlite_version": "3.46.1",
  "wal_reset_fix_known": false,
  "blocker": "sqlite_wal_reset_fix_not_verified",
  "certifies_storage": false
}
```

Accordingly, this environment is suitable for the offline synthetic checks
performed here but is **not approved by the runtime gate for real paper
transport**. Passing tests does not waive that gate. The actual paper host must
run the storage check and satisfy the existing runtime and campaign probes.

Source inspection confirms the paper delivery ledger retains `synchronous=FULL`,
WAL mode for initialization, `BEGIN IMMEDIATE` for mutations, and pinned-head
validation. Read-only inspection uses `query_only=ON`. The new custody witness
requires and verifies rollback-journal `DELETE` mode and `synchronous=EXTRA`,
with separate private durable storage. These are configured code requirements,
not measurements of a production filesystem's persistence guarantees. Consistent
recovery copies use SQLite's backup API and verify the resulting exact ledger
head; copying only a live main database file is not the recovery workflow.

## Additive compatibility boundaries

| Existing interface | Preserved behavior / explicit extension |
| --- | --- |
| `VerifiedPrefixReader`, `prefix_reader=` | Preserved full-byte disk hashing and append-only parsing; returned rows now resist caller mutation |
| Worker `stream_hints=True` / `--paper-stream-hints` | Preserved entry points; now use strict generation-fenced reconciliation, also exposed as `--paper-trade-updates` |
| Cost source v1 | Existing independently reviewed normalized-content workflow remains readable; no raw-recompilation claim is implied |
| Cost source v2 / `paper-normalize-cost-source` | Existing CSV interchange schema and CLI remain available, with their original proof scope |
| Cost source v3 / `paper-prepare-cost-source` | Separate explicit schema for scoped fee statements, original receipt-clock quotes and optional pinned coverage recompilation |
| `paper-prepare-round-trip`, `paper-verify-reviewed-round-trip` | Existing workflow retained; full raw-account closeout uses distinct `paper-prepare-account-closeout` and `paper-verify-reviewed-account-closeout` names |
| Existing checkpoint witness protocol | v1 receipt schema and signature domain remain in `paper_checkpoint_witness.py` |
| New custody transport | v2 request/receipt schemas and a distinct v2 signature domain; new `paper-custody-*` commands do not reinterpret v1 receipts |
| Existing research closeout | Existing CLI remains available; richer diagnostics and evidence-acquisition planning use separate commands and pinned plans |

The custody trust manifest remains version 1, while the new transport's request
and receipt are version 2. Schema labels and signature domains are deliberate
compatibility boundaries; a receipt from one protocol cannot silently serve as
proof under the other. Legacy CSV row reproduction similarly does not acquire
the stronger v3 scoped-original/coverage verification claim.

## Verification status and limits

This record establishes the differential results above against an exact published
baseline. During integration, focused suites also exercised the retained worker
shutdown behavior, stream/REST races, journal corruption, bounded interleavings,
source tampering, fee/cash conservation, custody transport and missing-data
denominators. Those focused results are **provisional integration evidence**;
the integration runbook and the new PR must report the final complete-suite
count, static-analysis result, capture benchmarks and exact-head CI receipt.

No previous PR's test count is relabeled as the new head's result. No broker
request, real order, witness deployment, automatic rearm, policy promotion or
capital allocation was performed by this differential check. The unchanged
goldens demonstrate preservation of their finite fixtures, not equivalence for
every input or a claim of improved trading performance.
