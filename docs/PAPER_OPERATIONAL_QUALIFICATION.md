# Paper operational qualification release

This extension is review-only. It does not install an order worker, alter risk
limits, initialize the ledger, arm a latch, connect to live trading, or prove
economic performance. Use the existing PR19 staging and prospective study
commands for authority and statistical qualification.

## 1. Dedicated host rehearsal

Provision an isolated Linux host in the approved DigitalOcean project. Install
a reviewed Python 3.13 build with the SQLite WAL reset fix, Git, and a virtual
environment. Check out the exact reviewed commit (detached), install
`.[dev,databento,paper-evidence]` from approved dependencies. Keep state,
benchmarks, credentials, archives and reports outside the checkout. Do not
install secrets into the repository or reuse a live brokerage account.
Run from the deployed interpreter:

    python -m scorpion.paper_host_probe --repo /opt/scorpion --revision COMMIT \
      --state /var/lib/scorpion --benchmark-out /private/hyperion.json \
      --out /private/preflight/host.json

This checks source identity, clean checkout, Python minor, dependency conflicts,
free disk, linked SQLite patch status, committed versus uncommitted WAL
visibility and database reopening. Hyperion runs its matched ABBA workload on
the state filesystem. The review recomputes p99 from raw samples, demands
matched rosters and checks absolute 15 ms core / 150 ms durable budgets and
10% relative p99 degradation. A blocked run is not a license to change the
threshold or omit an unfavorable trial. It does not certify crash power-loss
behavior, clock sync, cgroup/physical isolation, or broker-path latency.

## 2. Joint release review

Collect the seven artifacts in PR19_PAPER_CAMPAIGN_STAGING.md and independently
sign the original preflight receipt. For this stricter command,
opening-checkpoint.json must be the original signed checkpoint receipt,
not an unsigned summary, and historical-corpus.json must be the completed
handoff-review output described in section 5 (not a bare corpus result). The checkpoint public key is obtained independently
from the witness, never from a self-declared evidence file. Obtain exact-head
CI run and full job list from GitHub using an authorized read-only client.
Retain the exact response bytes and their SHA256 pins separately. The run
must contain id, run_attempt, head_sha, name, status, conclusion; jobs must
include total_count and jobs entries with id, run_id, run_attempt, head_sha,
name, status, conclusion and step names/conclusions. Never reconstruct a green
report manually from a screenshot.

    python -m scorpion.paper_release_review \
      --trust /private/trust.json --trust-pin TRUST_PIN \
      --receipt /private/preflight-receipt.json --receipt-pin RECEIPT_PIN \
      --artifacts /private/preflight --revision COMMIT --opening-head HEAD \
      --checkpoint-public-key WITNESS_PUBLIC_KEY_HEX \
      --ci-run /private/ci-run.json --ci-run-pin RUN_PIN \
      --ci-jobs /private/ci-jobs.json --ci-jobs-pin JOBS_PIN \
      --benchmark /private/hyperion.json --out /private/release-review.json

The command verifies the stage signature, artifact pins, risk and worker
scope, actual opening checkpoint signature, exact head/run attempt and
required successful job steps, plus the host rehearsal and raw benchmark.
Expiry or any blocker yields a nonzero exit. A successful review remains
review-only. The independent operator must verify provider-origin evidence,
physical custody, clock synchrony, deployment isolation and actual risk
authorization before any existing paper worker can be separately activated.
No automatic resume. Keep execution and research on separate accounts/hosts.

## 3. End-of-session closeout

Stop and seal the worker and source journal. Independently collect the
provider response archive using the existing paper-collect-venue command
after the pinned session close. Export the final ledger checkpoint and have
the independent witness accept it. Retain the capture and checkpoint pins
outside the execution host. Transfer a private read-only ledger copy with its
verified head (use the established backup/SQLite snapshot workflow, not a
plain copy of an active WAL database).

    python -m scorpion.paper_closeout_review \
      --journal JOURNAL --audit AUDIT --worker WORKER --worker-pin WORKER_PIN \
      --risk RISK --ledger LEDGER --ledger-head HEAD \
      --capture VENUE_ARCHIVE --capture-pin VENUE_PIN \
      --checkpoint CHECKPOINT --checkpoint-pin CHECKPOINT_PIN \
      --witness-public-key WITNESS_PUBLIC_KEY_HEX --revision COMMIT \
      --out /private/closeout/YYYY-MM-DD.json

Replays provider GET evidence with the existing collector parser; compares
all orders, positions and cash against the original sealed ledger, verifies
checkpoint signature/head/sequence, checks individual fills against order
quantity and notional, and preserves operational blockers. An unexplained
cash residual or rounded average difference requires investigation rather
than silently inventing a fee. A no-fill session does not establish lifecycle
evidence; a reconciled round trip is not live profitability. Revision is
declared by the operator and must be independently matched to the deployment.

## 4. Endurance denominator

Before the first session, retain a SHA256-pinned plan independently:

    {"schema":"scorpion.paper-endurance-plan.v1","authority":"REVIEW_ONLY",
     "revision":"COMMIT","account_id":"PAPER_ACCOUNT",
     "registered_at":"UTC_ISO_TIME","first_session":"YYYY-MM-DD",
     "last_session":"YYYY-MM-DD"}

The plan must cover at least 20 exchange sessions. Reserve a separate
prospective economic study with the existing paper-study-reserve command;
the operational roster is not that statistical registry. Maintain a separate
externally pinned JSON index whose sessions map is keyed by date:

    {"schema":"scorpion.paper-endurance-index.v1",
     "manifest_sha256":"PLAN_PIN","sessions":{"YYYY-MM-DD":"CLOSEOUT_PIN"}}

    python -m scorpion.paper_campaign_progress \
      --manifest PLAN --manifest-pin PLAN_PIN --index INDEX --index-pin INDEX_PIN \
      --evidence-dir /private/closeout --out /private/progress.json

Every exchange session remains visible as pending, missing, blocked,
reconciled without a round trip, or reconciled with a round trip. Rejects
wrong account/revision, chronology, reused evidence and inconsistent status.
An endurance report is not economic qualification. Independent retention
of the original roster and receipt pins is essential.

## 5. Historical admission

Retain an independent roster of every original archive, e.g.:

    {"schema":"scorpion.historical-handoff.v1","usage":"HISTORICAL_DEVELOPMENT_ONLY",
     "archives":{"archive.zip":"ORIGINAL_SHA256"}}

    python -m scorpion.paper_historical_handoff --manifest MANIFEST \
      --manifest-pin PIN --archive-dir /private/archives --out /private/handoff.json

Missing and unexpected archives block; all present files are audited with
the existing bounded archive reader and corpus duplicate accounting. Use the
entire handoff review as historical-corpus.json for the stricter release review.
No historical file becomes prospective validation evidence. Verify rights,
instrument mappings, receipt timestamps, CSV/Parquet equivalence and quote
coverage separately before relying on historical estimates. No data is
committed or transferred by these commands.

## Deployment access

Authenticate DigitalOcean in a trusted operator session (never paste a
token into source, shell command arguments, CI logs, or chat). A project ID,
region, approved existing droplet or monthly budget, public SSH key and
separate witness host are necessary. The control-plane token is not needed
on the trading host. Install Databento and isolated Alpaca paper credentials
through a root-readable secret manager or restricted service credentials.
Use authorized Discord bot access only. No live credentials.

The host/collector/report tools have no order submission path, and the
existing worker is not activated by any command in this guide.
