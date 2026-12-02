# Paper assurance and research lab

This additive extension builds on PR #17 at
`56da2db876edc3399082ec26923e39eac12616fa`. It combines the stronger local
prototype with the published branch, preserving existing APIs, frozen strategy
rules, ledger history, operator limits and independent promotion gates.

The objective is more useful, independently checkable paper evidence per unit
of engineering and research effort. It does not claim profitable performance,
authenticated provider validation, deployed independent custody, or live readiness.

## What changed

| Area | Implemented behavior | Boundary |
| --- | --- | --- |
| Paper stream | Optional fixed-paper WebSocket, bounded parsing, generation fencing, latest-observation checks and independent REST reconciliation | A hint cannot certify a fill or release a reservation |
| Durable journal view | Active writer exposes immutable fsync-backed deltas; hot-path reader hashes and parses each new byte once | Final sealing and standalone reads still verify disk bytes |
| Custody v2 | Separately operated mTLS witness, pinned client certificate, Ed25519 receipts, exact suffix verification, full retained-history replay and expected-parent CAS | Signature validity does not prove physical custody independence |
| Forensic backup | SQLite backup API, actual page-size byte bound, integrity check and exact retained-head verification | No loose main-file copy; no automatic resume |
| Original sources | Cost-source v3 recompiles scoped fee statements, independent receipt-clock quotes and optional original coverage declarations | Provider authenticity and completeness require review |
| Full account closeout | Opening/closing account, original entry draft, native full-account activities, entry/exit fees, conditional exits and exact cash/inventory conservation | Unsupported movements or corrections withhold conclusions |
| Activity revisions | Later bounded all-activity recapture and exact added/changed/removed row comparison | Matching later observations cannot clear earlier review findings or establish finality |
| Research diagnostics | Fixed-plan opportunity decay, observed-fill markouts, benchmark-relative cash return, exact attribution, prior-only fill forecasts and paired Brier scores | Full missing-session support remains; no invented fills or factor-alpha claim |
| Evidence-acquisition plan | Recomputed original cohort, integrity-first repair ranking, affected evidence identities, per-metric maximum conditional uncertainty reduction | No expected alpha, guaranteed research ROI or autonomous training |
| Assurance graph | Immutable private input snapshots, exact source/order bindings, scope/clock checks, signed checkpoint verification and read-only account reconciliation | Every failed prerequisite remains visible; no authorization is emitted |
| Runtime lab | Actual ledger/dispatch/cancel/journal failure scenarios plus 40 admissible stream interleavings in a fixed model | Synthetic finite model; no broker connection or deployment certification |
| CI provenance | Exact PR-head checkout, SHA-pinned Actions, no persisted checkout credentials, bounded job and retained synthetic rehearsal JSON | Does not certify the deployment host or resolve application dependency provenance |

## Four new decision tools

### 1. Explain which evidence actually supports a session

`paper-assurance-case` builds a dependency graph directly from pinned originals.
It does not accept a caller's claim that a session passed. Inputs are copied into
private temporary snapshots, and the ledger is backed up consistently with its
WAL before checking the externally retained head. Original evidence is not edited.

Checks include:

- Risk account/date scope and exact worker risk pin.
- Clean-close source/audit receipts, frozen rules, and both ISO and native
  nanosecond observation clocks relative to the requested cutoff.
- The authorization's opening head at ledger sequence 1.
- Actual journal prefix hashes, original decision/intent hashes, quantities,
  prices, conditional exits and operator exit limits.
- Exact frozen deadlines and quote-age admission windows, reservation clocks,
  and continuity through each original dispatch prefix. Later interruptions do
  not retroactively invalidate an earlier admitted prefix.
- Complete candidate disposition and reservation coverage, timing telemetry,
  terminal shutdown and local inventory state.
- Witness signature, trust scope, receipt cutoff and membership in the exact
  current ledger chain.
- Independently captured venue account/order/fill bytes and anchored recovery
  reconciliation, retaining any unwitnessed suffix as a review finding.

Nodes are `VERIFIED`, `MISSING`, `INVALID` or `BLOCKED`. The report's
`repair_frontier` identifies failed prerequisites that can be addressed now and
lists their dependent checks. Ranking uses the number of dependent checks,
not an invented profit or confidence score. `EVIDENCE_LINKS_CHECKED` means only
that these explicit technical links passed. Economic qualification, provider
authenticity and physical independent custody are not certified by this tool.

The input contract is `scorpion.paper-assurance-case.v1`:

```json
{
  "schema": "scorpion.paper-assurance-case.v1",
  "authority": "RECOVERY_REVIEW_ONLY",
  "session_date": "2026-12-03",
  "account_ref": "PAPER_ACCOUNT_UUID",
  "ledger": {"path": "paper.db", "head": "EXTERNALLY_RETAINED_LEDGER_HEAD"},
  "artifacts": {
    "risk_policy": {"path": "risk.json", "sha256": "RISK_FILE_PIN"},
    "worker_authorization": {"path": "worker.json", "sha256": "WORKER_PIN"},
    "source_journal": {"path": "session.jsonl", "sha256": "JOURNAL_PIN"},
    "worker_audit": {"path": "worker.jsonl", "sha256": "AUDIT_PIN"},
    "venue_source": {"path": "venue.json", "sha256": "VENUE_PIN"},
    "checkpoint_trust": {"path": "custody-trust.json", "sha256": "TRUST_PIN"},
    "checkpoint_receipt": {"path": "custody-receipt.json", "sha256": "RECEIPT_PIN"}
  }
}
```

All placeholder pins must be real lowercase SHA-256 values. Paths may be
absolute or relative to the case file. Journal clean-close sidecars must be
present next to the originals. Omitted artifacts remain missing; they are not
waived. The account/session and whole case declaration must also be pinned.

```sh
python -m scorpion paper-assurance-case \
  --case /private/case.json --case-sha256 CASE_PIN \
  --as-of 2026-12-04T00:00:00+00:00 --out /private/assurance.json
```

### 2. Rehearse failures before a broker session

```sh
python -m scorpion paper-runtime-lab --out /private/runtime-lab.json
```

This command accepts no account, venue, ledger or credential inputs. It creates
its own temporary synthetic state and invokes the actual production primitives.
The four scenarios cover uncertain submission, uncertain cancellation with a
partial fill, state regression/stale parents, and same-size journal tampering.
The stream model enumerates 40 admissible schedules, including current and stale
REST snapshots. Tests deliberately break reservation and generation safeguards
and verify that the laboratory reports failure.

The result contains per-case evidence, every explored schedule, frozen-rules and
implementation fingerprints, and a deterministic report hash. CI retains this
JSON for 30 days. This is executable regression evidence, not exhaustive formal
verification or a real-host latency/durability certificate.

### 3. Choose the next evidence to acquire

```sh
python -m scorpion paper-evidence-acquisition-plan \
  --plan /private/diagnostics-plan.json --plan-sha256 PLAN_PIN \
  --cohort /private/cohort.json --inputs /private/inputs.json \
  --trust /private/outcome-trust.json --cost-policy /private/cost-policy.json \
  --as-of 2026-12-04T00:00:00+00:00 \
  --economic-inputs /private/economic-inputs.json \
  --raw-inputs /private/raw-inputs.json --raw-inputs-sha256 RAW_INDEX_PIN
```

The command rebuilds signed original cohort inputs and the fixed diagnostic
plan. It separates integrity repairs from acquisition tasks and identifies the
specific sessions, sources, routes or fills behind uncertainty. Its bounds are
the maximum conditional reduction in identification width if eligible original
evidence completely resolves the issue. Guaranteed reduction remains zero.
Different metric units are never added, and action benefits can overlap.

Historical prices downloaded later cannot substitute for contemporaneous
receipt-clock evidence. Later review cannot retroactively improve a historical
forecast. Ineligible horizons and absent earlier history produce prospective
tasks with no invented historical repair credit.

The diagnostic builder additionally checks when the *session denominator*
became available. An empty session, or one with no candidates of a given role,
remains uncertain until its signed completeness evidence predates the embargo
cutoff. Otherwise historical forecasts could silently use hindsight.

### 4. Detect evidence that changes after close

Alpaca's account-activity filters use creation time; nontrade fees can be created
on the following UTC day. The new revision collector therefore repeats the
complete original-midnight-to-later-cutoff window, with bounded pagination and
two agreeing passes. Each pass explicitly checks the expected account and USD
currency before collecting activities.

`paper-compare-account-activity` compares pinned captures without changing the
earlier files. It shows added, changed and missing identities, exact known fee
deltas, and old/new row hashes. Unsupported corrections or ambiguous allocation
remain review findings. `NO_CHANGE_OBSERVED` does not claim settlement or fee
finality and does not erase a prior `REVIEW_REQUIRED` result.

## Existing command and format compatibility

| Existing interface | Preserved behavior | Stronger addition |
| --- | --- | --- |
| `--paper-stream-hints` / `stream_hints=True` | Remains accepted | Uses strict stream gate; `--paper-trade-updates` is an alias |
| `VerifiedPrefixReader`, `prefix_reader=` | Complete committed-prefix disk hashing retained | Active writer can provide a separate immutable delta capability |
| `paper-checkpoint-*` v1 | Existing export/accept/verify envelopes and APIs | Distinct `paper-custody-*` v2 protocol, key domain and endpoint |
| Cost-source v1/v2 | Existing declarations and v2 CSV replay remain valid under their prior scope | Source v3 proves original scoped fee/receipt/coverage recompilation |
| `paper-prepare-round-trip` | Existing attested closeout API remains | `paper-prepare-account-closeout` reconstructs full original account activity |
| `paper-research-closeout` | Existing fixed-plan diagnostic API remains | `paper-research-diagnostics` and acquisition planning add stronger denominators and bounds |

The storage runtime check rejects unknown WAL-fix versions and the withdrawn
SQLite 3.52 series before real paper transport. Offline tools and explicitly
injected synthetic transports remain usable. The witness uses separately
verified DELETE/EXTRA settings. Neither version checks nor synchronous settings
prove that a deployment's actual hardware honors durability.

## Operational sequence

1. Review this stack and its CI evidence. Run the offline runtime lab and the
   actual intended host's storage, capture and existing read-only entitlement probes.
2. Before observation, freeze the risk/worker plans, exit limits, session roster,
   independent outcome trust, cost/diagnostic plans, capture universe and custody trust.
3. Establish separate custody, initialize its witness explicitly, and independently
   retain the opening receipt. Begin opening-account and independent quote capture.
4. Start the separately authorized supervised paper worker. Every optional
   network feature remains an explicit operator command/flag.
5. Retain ongoing checkpoint receipts and preserve clean-close source/audit
   journals plus a consistent final ledger copy.
6. Collect and reconcile account/order/fill/activity originals. Compile unsigned
   outcomes, costs and full account closeout; independent review and signatures
   remain required before economic admission.
7. Build the assurance graph, run diagnostics and acquisition planning, and
   recapture later account activities to detect revisions.
8. Submit proposed research/policy changes to the existing independent study and
   promotion gates. No new tool can self-promote, rearm or submit live orders.

## Detailed runbooks

- [Baseline attestation](APEX_BASELINE_ATTESTATION.md)
- [Stream and durable view](PAPER_STREAM_AND_DURABLE_VIEW.md)
- [Checkpoint custody](PAPER_CHECKPOINT_CUSTODY.md)
- [Raw sources, full closeout and revision collection](PAPER_EVIDENCE_AUTOMATION.md)
- [Fixed-plan diagnostics](PAPER_RESEARCH_DIAGNOSTICS.md)
- [Evidence-acquisition semantics](PAPER_EVIDENCE_ACQUISITION.md)
- [Runtime laboratory scope and limits](PAPER_RUNTIME_LAB.md)

## Verification and primary references

The completed local integration passed **863 tests in 13.91 seconds**, Ruff over
`src` and `tests`, and strict mypy over **243 source files**. This is 166 tests
beyond the published PR #17 baseline of 697. Both existing capture benchmarks
verified every requested record and exact receipt, with no failures. The local
interpreter was CPython 3.13.5; its SQLite 3.46.1 remains refused for real paper
transport. The exact published head and remote CI result are recorded in the PR.

CI runs Ruff over `src` and `tests`, strict mypy over `src/scorpion`, the entire
pytest suite, the offline runtime lab, and both existing synthetic capture
benchmarks. New tests include source tampering, validly repinned contradictions,
stream races, late labels/empty denominators, late fees and revisions, exact cash
conservation, witness forks, actual loopback mutual TLS and WAL-aware backups.

- [Alpaca trade-update protocol](https://docs.alpaca.markets/us/docs/websocket-streaming)
- [Alpaca activity creation clocks and pagination](https://docs.alpaca.markets/us/reference/getaccountactivities-2)
- [SQLite synchronous durability modes](https://www.sqlite.org/pragma.html#pragma_synchronous)
- [SQLite WAL-reset fixes](https://www.sqlite.org/wal.html)
- [GitHub Actions security and immutable action pins](https://docs.github.com/en/actions/reference/security/secure-use)

All test trading inputs are synthetic. No actual provider session, order,
independent-host deployment, model training, policy promotion or capital
exposure was performed while implementing this extension.
