# Institutional observatory (research only)

This extension consumes entitled, operator-normalized market evidence and public
SEC records as separate branches. It does not route orders, infer an anonymous
print's owner, certify alpha, dynamically load execution logic, buy data, or
publish licensed data. No external service is provisioned by this change.

## Evidence contracts and mode

All normalized timestamps are integer nanoseconds since Unix epoch. Distinguish
venue event, vendor capture, and local knowledge time. The adapter requires
local knowledge no earlier than capture; it refuses negative apparent latency
rather than silently correcting clocks. This is not PTP certification.

- `institutional_edgar`: explicit opt-in HTTPS submissions/document acquisition
  restricted to data.sec.gov and www.sec.gov paths, no redirects, bounded
  responses, serial 4 requests/s per client, named organization/contact UA.
  Operator must coordinate aggregate SEC usage across clients. Recent submissions
  metadata includes 13F, 13D/G and Form 4 accession, acceptance and receipt clocks.
  No crawling, third-party scraper, automatic paid data request or endpoint
  probing. The metadata parser does not cover older submission pages.
- `institutional_filings`: parse raw 13F information-table XML with explicit
  historical reported-value unit; combine only identical CUSIP and unit, exclude
  calls/puts/principal from common share concentration. Amendments are explicit
  successor links; partial/new-holdings amendments remain incomplete rather than
  invent a complete portfolio. Report share differences only on common CUSIP,
  no transaction labels for position changes. Named 13D/G ownership notices are
  normalized external evidence (not raw Schedule XML parsing or activist NLP).
  Form 4 XML parser selects P/S, which do not prove open-market-only execution.
  Normalized ownership notice history is publication/knowledge gated; amendment
  history is retained, not silently collapsed. CIK/CUSIP mapping and corporate
  action adjustment are not inferred.
- `institutional_feed_adapter`: existing typed OptionMarketEvent (OPRA) bridge,
  Databento trades-field bridge with explicit publisher and instrument mapping.
  Unreviewed provider flags and actions fail closed (including otherwise benign
  flags until mapped); sale conditions default UNKNOWN. Raw DBN/MBO/ITCH/PITCH
  adapters, correction semantics and symbol history require provider-specific
  qualification. Vendor ts_recv is not local observation time.
- `institutional_flow`: one normalized authoritative source per instrument
  expected; explicit venue classification, correction/cancel revision chain,
  dual-as-of quote selection, no fallback after conflicting quotes. Quote-test
  estimated side is not proven aggressor. Off-exchange includes non-ATS; no
  hardcoded venue ID D. Block volumes and signed-volume uncertainty bounds use
  observed prints, not total market coverage. Options burst clusters are
  first-event anchored, disjoint, distinct-venue counts, not confirmed ISOs or
  legs of a common order. Cross-leg hedge status remains unknown.
- `institutional_book`: bounded deterministic visible L3 state, explicit initial
  empty RESET, ordered normalized sequence, strict size reductions, displayed
  same-price queue ahead, depth-weighted imbalance and microprice. Any sequence,
  timestamp or order fault invalidates the stream. Same-size visible
  replenishment is only a candidate, not an iceberg, reserve estimate or
  evidence of institutional intent. Vendor snapshot and normalization must be
  qualified separately. No raw protocol decoder, hardware or speed claim.
- `institutional_dynamics`: fixed matrix exponential Hawkes update, conservative
  integrated-kernel column-sum stability bound; observed receipt-arrival
  intensity, not fitted direction or endogenous attribution. Corrected prints
  excluded rather than retroactively inventing arrival history. Greek scenario
  arithmetic takes assumed signed inventory sensitivities; never exact dealer
  positions or forced trades. FINRA-style daily short volume fraction is not
  short interest, DIX, or accumulation. Fixed two-sided CUSUM is alert-only,
  not BOCPD or automatic weight change.
- `institutional_cross_asset`: fixed positive lag, disjoint temporally purged
  fit/holdout pairs, embargo at least lag horizon, late/missing pairs excluded,
  no interpolation, minimum 20 pairs for descriptive Pearson correlation.
  No Granger/transfer-entropy or causal certification; the selected lag is
  caller-declared, not demonstrated prospectively registered.

## Run

Create restrictive private directory (0700) and files (0600). Use
`python -m scorpion.institutional_edgar --help` for explicit public data
acquisition; operator supplies organization/contact and exact CIK/document.
Preserve raw bytes and printed digest and observed receipt timestamp.
Never set a historical knowledge clock back to report quarter or acceptance.

`python -m scorpion.institutional_observatory normalize-13f --help` accepts
pinned XML and pinned metadata object (accession, manager, form, period,
accepted_ns, known_ns, completeness, supersedes). Only raw XML supplied by
operator is parsed; metadata clock and completeness are declarations.
`normalize-form4` accepts pinned ownership XML; align to SEC acceptance and
actual knowledge time before supplying normalized notices.

`python -m scorpion.institutional_observatory analyze --help` accepts a
byte-pinned JSON object with schema scorpion.institutional-observatory.v1,
authority RESEARCH_ONLY, data_class SYNTHETIC / DECLARED_HISTORICAL /
DECLARED_PROSPECTIVE, venue_map, quotes, prints, books, filings,
ownership_notices, short_volume, hawkes (null or fixed model spec),
greek_scenarios, regime_values, cross_asset, policy. Empty branches are
explicit arrays, not proof of zero activity. See typed dataclasses and test
fixture for exact fields and default_policy() for fixed research settings.
Output is private pinned report, separate named and anonymous evidence; no
composite directional signal is generated and no orders are authorized.

`evidence_claim` bridges the report to market_research_frontier with declared
visible-evidence digest, record digest and a caller-assigned leakage group.
Use this as provenance only, not verified labels. The report's knowledge time
rounds *up* to milliseconds. A trusted campaign operator must register study
roster, outcome source and elapsed label independently, retain registry head
outside state, and use independent source attestation. A different subset or
relabeled data can still evade declared identities: do not treat this as
proof of statistical independence.

## Verification ceiling / deployment plan

The CI harness uses synthetic fixtures only. SEC public access is optional
and not a substitute for verified local SEC acquisition. Provider capture
licensing, non-display use, derived products and redistribution rights must
be confirmed for each dataset; do not infer them from an API key. No active
liquidity probing, front-running, order-preemption, manipulative tactics,
counterparty targeting, or unattended model hot swaps are included. Preserve
existing supervised paper order authority boundary. No real trades submitted.

Next qualification: entitled equity and options sample, independent coverage
and corrections audit, clock-quality evidence, replay against official book
snapshots, amendment and corporate-action reconciliation, preregistered
purged walk-forward and counterfactual execution tests, independent
compliance review, dedicated paper worker and controlled supervision.

Bare-metal DPDK, PTP hardware timestamping, FPGA/AVX, SVI calibration, dealer
inventory estimation, direct multicast, cross-venue clock calibration,
securities lending, ETF baskets, active probing and actual exchange routing
remain separate hardware, data, licensing, compliance and validation projects.
No claimed microsecond targets are measured here. No causal DAG or predictive
alpha is asserted.
