# Options King dedicated receiver (capture only)

Extends the isolated Options King campaign in PR 22. Uses the existing official
Discord client and atomically ordered raw-receipt writer, not a competing parser,
browser poller, personal token or live brokerage worker.

**Activation requires independently verified server-owner permission**, including
permission to retain trade calls and their edits for private research. The
authorization reference/environment flag is an operator attestation, not proof
of that permission. Do not run until the owner has granted bot access to the
designated channel and approved the intended data use.

## Operator runbook

1. Obtain an approved official bot installation, scoped to the designated
   Options King channel. Enable the required Message Content permission in
   the Discord developer settings. Read access only; no admin or send rights.
2. Provide authorized publisher IDs through the deployment's secret/config
   manager. Never use personal account credentials or embed them in Git.
3. Provision a separate OS-owned private capture directory (0700) and a new
   private database path therein. No shared shares/paper account or database.
4. Supply the following environment configuration through the runtime manager:

| Variable | Purpose |
|---|---|
| SCORPION_OK_DISCORD_BOT_TOKEN | Official bot secret |
| SCORPION_OK_AUTHOR_IDS | Comma-separated approved author IDs |
| SCORPION_OK_AUTHORIZED | YES only after verifying owner authorization |
| SCORPION_OK_APPROVAL_REF | Private reference to the authorization record |
| SCORPION_OK_CAPTURE_DB | Dedicated path in the private directory |
| SCORPION_OK_MAX_LAG_SECONDS | Explicit freshness policy; default 30, range 1–300 |

Start with `python -m scorpion.options_king_receiver`. Do not use the general
`scorpion-ingest` process for this isolated campaign. The receiver does not
import the trading pipeline or broker, cannot create proposed effects or
submit orders, and can only persist raw evidence. Keep the receiver's service
account free of broker credentials. Use a single operator-managed instance
and no blind restart loop.

## Semantics and limits

- Exact guild/channel/author filters are applied before raw materialization.
- Existing atomic receipt writer preserves source, receipt, and edit times;
  duplicate deliveries are idempotent. The dedicated file pins scope and
  operator authorization reference digest. Changing policy requires a new
  campaign. Existing execution databases are refused.
- Captured messages are untrusted evidence, never commands. No entry or exit
  is inferred by the receiver. No order submission or futures transfer.
- Cached edits are captured; missing edit context, deletion, disconnect or
  callback errors trigger fail-closed capture termination and a gap record.
  Rejected authorized messages leave a gap marker. Embed-only messages need
  format qualification before downstream consumption. Attachments and
  history are not fetched. No completeness claims from a quiet channel.
- The printed exit summary contains counts only, no call text or identifiers.
  Matching counts are not cryptographic proof of integrity or completeness.
  On every restart the journal marks an unobserved interval. The operator
  must review gaps before admitting the dataset for paper research.
- Local file privacy is not encryption; use a trusted local filesystem,
  restricted service account, encrypted volume, private retention policy
  and independent backup. Do not push raw DBs or provider content to Git.
  This repository is public.

## Optional provider-owned push path

If MFF provisions a signed publisher grant, the existing publisher verifier
can use `capture_signed_publisher` as an alternate input to the same pinned
receipt journal. A bot and approved publisher share revision identity: a
matching message delivered over both routes creates exactly one receipt.
This is a library boundary, not an externally deployed HTTPS server. A false
return is not a successful acknowledgement; a reviewed transport needs an
explicit retry/duplicate response contract. No endpoint is exposed here.

## Qualification gates

Run focused synthetic tests, full repository CI and an owner-approved
read-only canary. Compare receipt IDs and edits against a separately
authorized reference sample; measure message-to-receipt age, duplicates,
missing events, blank/embed-only frequency and gap intervals. Downstream
normalization should consume a reviewed snapshot through the existing
deterministic parser, not reuse this database as a general execution queue.
The paper campaign still needs an authenticated isolated options paper
account, independently verified market-data entitlements, reconciliation
and risk approval. Futures remain research-only.

No deployment, real signal access, external paper account authentication,
or brokerage activity is implied by the addition of this receiver.
