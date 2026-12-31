# Screenshot-to-shadow execution and institutional control extensions

## Authority and workflow

This is a **research-only** pipeline. It never calls a broker and creates no
external order. The local shadow ledger assumes fills at the signed quote ask;
these are deliberately not broker fills, actual market fills, realized P&L or
evidence of alpha. The existing supervised broker execution path remains
separate. Do not bypass its activation, reconciliation, eligibility or risk gates.

1. A trusted, read-only Discord capture adapter verifies the authorized guild,
   Options King channel, author and original message/attachment IDs. It
   obtains the PNG through its authorized channel access, stores it in a
   private licensed corpus, hashes the bytes and independently signs the
   source payload using the SOURCE domain. The capture adapter and production
   host are not deployed by this change.
2. Run local OCR in an isolated nonprivileged service without broker secrets.
   `python -m scorpion.screenshot_trade_intelligence --image /private/msg.png
   --source /private/source.json --source-pin SHA256 --out /private/ocr.json`
   produces a private unsigned OCR receipt with two Tesseract layouts (6 and
   11), word boxes, per-word confidence and image/engine digests. Inputs are
   bounded static PNGs. An independently managed OCR worker signs the receipt.
   Install Tesseract and English language data on the dedicated host. Pin and
   review the executable, dynamic libraries and trained data as deployment
   artifacts; the in-code engine pin is the executable digest only. Use
   sandboxing/cgroups (CPU, memory, disk, no network), not merely timeouts.
3. Independently retrieve a fresh contract-matched quote and sign the QUOTE
   payload bound to the original source. Quote timestamps, ask size, spread,
   maximum chase, session and the declared 100 multiplier must pass.
   Quote source authenticity and session claims are not proven by a signature.
4. The institutional memory CLI admits the signed source/OCR/quote evidence to
   its private CAS journal. An explicitly precommitted shadow campaign can
   automatically book a hypothetical entry in the same atomic transaction.
   The single-event `screenshot_worker.process` coordinator runs these steps automatically
   from an authorized signed source envelope and image: rejects replay before OCR,
   obtains an independently signed OCR receipt, calls a quote-only provider with
   the resolved contract (never OCR instructions), and atomically books via CAS.
   The deployment supplies separate signer and quote callbacks with bounded RPC
   timeouts and externally retained heads. No Discord or broker login is done
   inside the worker. Every successful/abstaining observation stays in the journal. No broker
   receipt is fabricated. The receiver returns only review-only intent records.

### Screenshot contract

The accepted grammar is deliberately small and anchored to the entire OCR
transcript (whitespace is normalized, case is normalized):

    BUY TO OPEN ABC 100C 2027-01-15 @ 1.25

The labeled Options King format is also accepted when it is the entire transcript:

    CALL / TICKER ABC / STRIKE $100 / EXP 2027-01-15 / CURRENT BID PRICE $1.25

These are fictional examples. An explicit ISO expiry, exact strike, C/P, and
premium are required; two OCR passes must agree exactly on every parsed field
and every word must pass the confidence floor. The existing Options King
message parser and existing eligibility overlay are consulted. Unsupported
chart-only images, P&L recaps, multi-trade screenshots, conflicting or embedded
instruction text, other channels, excluded symbols, ETF research-only cases,
zero-day and expired contracts do not generate candidates. No correction of OCR
digits or inferred ticker is allowed. A recent Discord message timestamp does
not prove the image itself is recent; after exact-byte and message dedupe,
a contract-wide repeat cooldown catches some reposts, not perceptual variants.
Do not invoke third-party OCR or LLMs on private channel material without rights.
PNG parser checks dimensions, allowed chunks, CRC, trailing data and static
format; it is not a replacement for decoder sandbox isolation.

### Manifest schemas

Using the existing institutional memory CLI, register
`scorpion.screenshot-policy.v1` once. Fields:
schema, authority=RESEARCH_ONLY, frozen_ns, expires_ns, authors (sorted
Discord snowflakes), source_key, ocr_key, quote_key (distinct Ed25519 public
keys), data_class (SYNTHETIC or DECLARED_EXTERNAL_PAPER), ocr_engine_sha256,
max_source_age_ns (up to 300s), max_quote_age_ns (up to 3s),
min_word_confidence_ppm (at least 850000), max_spread_ppm, max_chase_ppm,
max_contracts, max_debit_microusd, repeat_cooldown_ns (at least 300s).
All price and monetary values use integer microdollars. No secrets in manifests.

An evidence entry `scorpion.screenshot-evidence.v1` includes schema,
authority, policy_sha256, source, recognition, quote (null permitted for an
abstention), and as_of_ns. Each non-null envelope has payload and signature,
using the module's role-separated signing_bytes. Source includes policy pin,
guild_id, channel_id, author_id, message_id, attachment_id, image_sha256,
source_ns, received_ns, data_class. Recognition includes source_sha256,
image_sha256, engine_sha256, width, height, passes, completed_ns. Quote
includes policy_sha256, source_sha256, contract_key, quote_id_sha256,
data_class, event_ns, known_ns, bid_microusd, ask_microusd, ask_size,
multiplier and session_open. Inspect or sign using a protected worker,
not a chat, raw secret or mixed-trust process.

Use `scorpion.screenshot-lookup-input.v1` with report_sha256 to retrieve
a current candidate. Expired/quarantined evidence returns no candidate.
A candidate is **not** an order authorization. Quote-based reference-minus-ask
is observed price difference only, not an expected return or strategic edge.

Precommit `scorpion.screenshot-shadow-campaign.v1` before the first
screenshot entry, with schema, authority, screenshot_policy_sha256,
frozen_ns, expires_ns, max_entries, max_total_debit_microusd,
max_total_contracts. Submit `scorpion.screenshot-shadow-auto-input.v1`
with campaign_sha256 and nested evidence to atomically admit and hypothetically
book an eligible record, or retain the refusal. Registration must precede
source timestamps. A standalone `scorpion.screenshot-shadow-book.v1`
can book already-admitted evidence while fresh; exact replay is refused.
`scorpion.screenshot-shadow-status-input.v1` reports the aggregate debited
budget and contamination status. The campaign is entry-only and does not
replenish budget, model exits, consume actual capital or claim execution.

## Downstream revocations, margin forecasts and failure memory

`scorpion.revocation-delivery-preview-input.v1` takes receiver_policy and
receiver_pin and derives exact existing inbox revocation receipts solely for
affected passport trust. Sign using the independently configured inbox
revocation key. `scorpion.revocation-delivery-input.v1` takes the same
policy/pin, receiver_journal, receiver_head and signed revocation. It verifies
source quarantine and receiver trust, writes the existing receiver journal via
CAS and verifies readback. Retry with the committed receiver head and original
receipt/source head is idempotent. The two journal stores are not atomically
committed together; a failed local response requires receiver-head
reconciliation, not blind redelivery. No network transport or remote delivery
claim is provided.

`scorpion.margin-calibration-plan.v1` precommits a model_revision_sha256,
challenge_sha256, frozen_ns, predicted_maintenance (canonical instrument,
quantity, multiplier, maintenance_per_unit_microusd rows), and
maximum_underestimate_microusd. It must be before broker evidence arrives.
`scorpion.margin-calibration-input.v1` compares estimates to the exact
independently reviewed and reconciled declared snapshots on the same roster.
Unresolved, retrospectively observed, quarantined or unmatched snapshots
abstain. Cost underestimation cannot be offset by overly conservative
forecasts on other instruments. actual_broker_margin_verified remains false.
This is not portfolio-margin/SPAN calibration or venue risk certification.

`scorpion.research-failure-memory-input.v1` reports every learning attempt
including negative, unresolved, unmetered and quarantined results and repeated
declared failure fingerprints, plus screenshot refusal counts. Failure patterns
are descriptive, not causal attribution or a mandate to train.

Existing capture epoch and continuity, research frontier, regime qualification,
execution transfer, independently signed execution memory, and solvency
modules remain the foundation for the proprietary replay corpus, cross-regime
transfer, capacity-constrained alpha and genuine supervised paper truth.
No licensed dataset, independent host, receiver signing keys or new broker
session has been provisioned. Production integration requires permission,
source adapter, exact host and independently supervised paper testing.
