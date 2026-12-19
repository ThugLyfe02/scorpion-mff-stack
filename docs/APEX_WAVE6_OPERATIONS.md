# APEX VI — evidence precision, campaign custody, and forward decay

Research only. No live broker, vendor download, purchase, order, promotion, or
deployment is authorized. No historical edge or actual fill is established here.

## What changes

* **Native capture admission:** normalized MBP-1 integer prices and nanosecond
  event/receive clocks, dated instrument and publisher bindings, signed capture
  digest, exact local export ordinals, terminal event states, explicit refusal
  of bad flags, ambiguous timestamps, incomplete or overlapping segments.
  Local ordinals do not establish exchange sequence continuity. Original-export
  and definition digests are reviewer attestations, not independent DBN decoding.
* **Native paired replay:** immediate, displacement gate, retrace, and reverse
  arms across both matched standard/micro contracts, latency and friction
  grids, strict post-decision execution, fixed endpoint, marked excursion,
  explicit unknowns, and bounded operational work. Quote size is not proof
  of executable liquidity; capture delay is modeled, not a receipt log.
* **Receipt bridge:** original Discord message identity, snowflake creation,
  channel/guild and content binding, independent authenticated-by-signature
  collector export and conservative receive-time uncertainty. Edited evidence
  needs revision review. Proposals still require complete Wave V roster admission.
* **Campaign journal:** a private SQLite transactional hash chain, role-bound
  signatures, ordered artifacts, expiry, optimistic predecessor, exact retry,
  terminal suspension and separately retained checkpoints. Its stages record
  reviews, not substantive qualification or capital authority. Local storage
  alone cannot detect rollback; retain signed checkpoints independently.
* **Forward surveillance:** frozen per-session signal roster, matched candidate
  and baseline net cents, clipped adverse bounds for unknowns, exact mixture
  wealth, late/missing evidence and bounded rolling contrast. Conditional
  expectation assumptions and independence of actual reviewers are not proven
  by the program. Alerts are advisory only, never execution authority.

## Offline entry points

Run from the installed project:
```sh
python -m scorpion.apex_wave6_cli MODE --input evidence.json \
  --input-sha256 <sha256> --trust trust.json --trust-sha256 <sha256> \
  --out fresh-private-report.json
```
Each evidence JSON has top-level authority RESEARCH_ONLY. Trust registry is
separately pinned, with a keys array of TrustKey records. The native-manifest
mode takes plan, segments, records and omits trust arguments; it returns the
scope to sign, not an admission. Native takes those plus claim, frontier_policy,
native_policy. Inputs are normalized records, not raw DBN; a reviewed external
normalization and definition mapping are prerequisites. Never strip flags or
round timestamps to milliseconds. Verify original-export hashes at acquisition.

Receipt takes inventory, messages, receipts, channels, links, policy,
source_claim, observer_claim. Monitor takes roster, policy, seal, sessions,
observer_key_id, now_ms. Campaign commands require --journal PATH.
Campaign-init takes campaign; campaign-audit adds checkpoint and checkpoint_claim
(both null for an uncheckpointed audit); campaign-append adds transition, claim,
now_ms. Keep a separately trusted time source and trust registry. Output paths
must be new, private files; failed or interrupted report generation may leave
an empty file. Inspect the journal via audit before retrying an append.
See the dataclasses and test fixtures for exact schemas and signed domains.

## Operational admission gates

1. Obtain original read-permitted message exports and independent historical
   receipts, if available. Without historical receipts, use future collection
   or explicitly unknown historical timing; never fabricate reception.
2. Confirm dated contracts, purchased/entitled dataset, definitions, exchange
   session calendar, review normalization and actual data coverage. No download
   is performed by this implementation.
3. Seal a complete eligible roster and pre-register candidate families, cost
   assumptions and latency grids. Keep evaluation holdout unavailable to tuning.
4. Evaluate net paired effects with all unknowns retained and no result selection
   based on the holdout. Independent custodian controls release.
5. Obtain an authenticated paper account, pinned rule/risk policy, actual orders
   and independently reconciled broker paper fills through separately approved
   existing mechanisms. No automatic activation from a journal stage.
6. Monitor future matched sessions under a frozen roster and independently
   review alerts before any change. Never use the monitor as a strategy optimizer.

Local regression command:
```sh
PYTHONPATH=src:tests python -m unittest discover -s tests -p 'test_apex*.py' -q
```
