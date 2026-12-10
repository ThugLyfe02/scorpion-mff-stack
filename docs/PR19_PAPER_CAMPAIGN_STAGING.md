# PR19: external paper campaign staging and evidence custody

Status: blocked until genuine credentials, isolated host, approved policy and
independent witness are provisioned. No authorization is conveyed by this file,
a passing test suite, a signed packet, or a historical screening result.

## Stage A — historical development admission

On the private licensed-data host, record independently retained SHA-256 pins.
Run the corpus audit (repeat --source for each archive, maximum 32):

    python -m scorpion aegis-corpus-audit --source /private/archive.zip PIN --out /private/historical-corpus.json

The verifier parses a bounded private snapshot of exactly the pinned ZIP bytes.
The 31-file December handoff fits the roster bound; archive/member byte bounds
still apply, and any rejected source must be recorded rather than silently skipped.
Exact duplicate records and changed member paths are diagnostic, not message
identity or verified call revisions. Retain the original licensed files and
output privately. CSV/Parquet equivalence, contract definitions, event/receipt
clocks and quote-supported replay remain explicit work. Never promote old
research into prospective holdout evidence.

## Stage B — authenticated read-only checks

Pin a dedicated flat Alpaca paper account and approved equity-only risk policy.
Never use live credentials. Operator initializes the opening ledger separately
under the existing policy and witnesses its head. Store credentials only in
the deployment secret store. Install the optional databento and paper-evidence
extras. Run on the same pinned code and isolated host, not public CI:

    python -m scorpion paper-storage-check
    python -m scorpion preflight
    python -m scorpion paper-feed-probe --symbol APPROVED_SYMBOL --authorize-subscription
    python -m scorpion paper-campaign-check --worker-config WORKER --worker-sha256 WORKER_PIN --risk-policy RISK --ledger LEDGER --authorize-paper-api

The last two commands must produce real read-only results during the approved
regular session. A pre-open broker check is useful but cannot substitute.
Retain exact outputs privately; no credential values or licensed payloads in Git.
One usable quote does not prove sustained feed continuity. Snapshot/clock
latency is not execution latency. A failed probe stops staging.

## Stage C — independently reviewed preflight packet

An independent witness controls the Ed25519 private key and separately retains
the public trust file pin, expected code revision and opening ledger head.
Collect seven distinct JSON artifacts with these filenames:
broker.json, feed.json, host.json, risk.json, worker.json,
opening-checkpoint.json, historical-corpus.json. Broker and feed are genuine
command output, not manually reconstructed assertions. Host evidence must
include isolated deployment, clock health, storage and load measurements.
Opening checkpoint must be verified with the existing checkpoint verifier on
a separate witness host. The risk and worker bytes are the exact pinned inputs.

Trust JSON: schema scorpion.paper-preflight-trust.v1, witness_id, public_key
(raw Ed25519 hex), valid_from, valid_through (UTC ISO timestamps).
Receipt JSON has payload and signature (raw Ed25519 hex). Payload fields:
schema scorpion.paper-campaign-preflight.v1, authority REVIEW_ONLY,
trust_sha256, witness_id, code_revision, opening_head, witnessed_at, artifacts
(mapping each of the seven filenames to SHA-256 of exact bytes).
Signature covers DOMAIN + UTF-8 canonical_json(payload) using the module DOMAIN.
The verifier independently checks the receipt and every artifact pin, broker
scope, feed freshness and the historical-use boundary. It does not verify the
host/checkpoint contents or physical witness independence; these are explicit
manual review obligations. It cannot authorize the worker.

    python -m scorpion.paper_campaign_stage --trust TRUST --trust-pin TRUST_PIN --receipt RECEIPT --receipt-pin RECEIPT_PIN --artifacts PRIVATE_DIR --expected-revision COMMIT --expected-opening-head HEAD

Receipt expires after 15 minutes. Re-run checks after a policy/account/revision
change or expired packet. A successful result is only ready for operator review.

## Stage D — supervised campaign and finalization

Do not start unless the operator has approved the separately pinned policy,
account, opening head, host, exit limits, source allowlist and witness process.
First run a capture-only regular session with no worker authorization. Reconcile
journal, quotes, provider clock, source coverage, storage, queue and latency.
Use existing paper-campaign-report, paper-collect-venue, checkpoint commands
and independently verified cost/round-trip evidence. No automatic resumption.

Only after a separate human activation may the existing paper-only worker be
considered. Missing evidence, stale quotes, broker mismatch, unexplained
positions, account mutation, uncertainty, ledger divergence or witness outage
means halt and reconcile. Keep unknown sessions in the roster. Reserve the
prospective study before first exposure; keep training data and evaluation
disjoint and preserve zero-opportunity days. A passing offline campaign packet
or paper trial is not evidence of live profitability or live-order authority.
