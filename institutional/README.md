# Institutional research foundation

This additive lab is deliberately outside `scorpion_mff`'s execution imports. Its complete, unmodified upstream checkouts live under `vendor/` as Git submodules. The lock records exact commit and tree hashes, entry counts and license digests. It does not copy upstream history into Scorpion's own Git history or claim ownership. Upstream changes require explicit pin review and requalification.

| Upstream | Role | Access boundary |
|---|---|---|
| Jane Street agent_skills | Socratic tutoring for analysts, operator training and research review | One currently published skill; no Jane Street proprietary trading algorithms or models. Explicitly invoke teaching; never auto-load into a trading agent. MIT. |
| GS Quant | Offline returns and descriptive analytics; full SDK source for further risk and portfolio research | Apache 2.0; retain notices. Institutional Marquee APIs/data require separately provisioned credentials and entitlements. No API sessions created. |
| ArcticDB | Versioned time-series storage and data reproducibility | Source available under version-specific BSL terms; upstream documentation states paid production use. Only explicit disposable non-production synthetic evaluation here. Obtain written license clearance or verify an Apache-converted release before any production use. |
| arcticdb_mcp | Bounded historical paging qualification using its actual source | MIT; full upstream CRUD, pickle and maintenance tools remain available in source but are not exposed to Scorpion agents. |

## Hydrate and reproduce

From repo root, in an isolated research environment without broker/provider secrets:

```sh
git submodule update --init
python -m institutional.cli verify-sources
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r institutional/requirements-linux-py312.txt
python -m pytest -q tests
python -m institutional.cli demo --ledger /tmp/scorpion-institutional.sqlite --gs --arctic-nonproduction
```

The full root trees are pinned; ArcticDB additionally references eight nested C++ dependency submodules. For a separate reviewed native-build environment, hydrate those with `git submodule update --init --recursive vendor/ArcticDB` after reviewing its .gitmodules. The qualification uses the pinned ArcticDB 7.4.0 wheel, **not** a compiled binary from the locked development commit. No native source-build equivalence is claimed. Runtime dependency versions are recorded for Linux/Python 3.12; wheel hashes and other platforms still require release engineering.

The demo's data is synthetic; no returns from this demonstration validate a strategy. SQLite serves as the small reference ledger rather than a production time-series warehouse. Each observation has event time and knowledge time; the latest revision visible at the requested cutoff is selected. A sealed cutoff rejects retroactive admissions, and snapshot content is hashed. No data is sent externally.

### Agent surface

```sh
python -m institutional.mcp_server --ledger /tmp/scorpion-institutional.sqlite
python -m institutional.cli tutor-skill
```

The stdio server exposes only `snapshot_page` and `snapshot_statistics`. The process is restricted to an operator-selected synthetic ledger, a read-only SQLite connection and bounded results. It has no order placement, database administration, pickle, dynamic tool registration, remote listener or broker access. Do not mount real trading data or credentials into this process. This is not an OS sandbox: deployment must supply a credential-free account, read-only mount and network restrictions. Do not launch the unmodified upstream MCP server against a Scorpion database.

The upstream Arctic MCP is exercised separately inside a disposable local LMDB qualification; historical paging must preserve row count, version and exact observation digests after a subsequent write. GS Quant output must match the independent Python return/mean/std implementation. Both fail closed rather than silently replacing failed output.

### System placement and promotion

- MFF retains its existing parser, risk governor, broker, and execution logic. No existing trade activation or policy is altered.
- Stock Finder can later consume a reviewed research receipt, not an execution instruction. HIVE should consume only aggregate receipt IDs and health status through its existing reviewed read-only event contract; neither needs a second copy of these dependencies.
- Before any production rollout: confirm ArcticDB license; qualify native/runtime parity or a reviewed release; introduce provider entitlements and a schema-specific DataBento ingestion contract (event/receive times, sequence, correction lineage, corporate actions); test point-in-time historical replay; conduct independent load, recovery and access-control qualification. No production entitlement, API credentials, alpha performance or live activation is asserted.

## Private institutional campaign (P0/P1)

The new campaign consumes a **normalized quote capture** produced by an independently
reviewed DataBento/APEX normalizer. It does not call DataBento, request paid downloads,
or imply entitlement. It is complementary to the separate APEX metadata/capture
branch. The raw file bytes, normalized bytes and dated instrument-definition bytes
are pinned together; native DBN decoding equivalence and external completeness are
still explicitly unverified. A venue packet sequence is not assumed to be contiguous
per instrument. Raw flags are preserved; the upstream normalizer must classify
invalid/reset/withdrawal/gap messages and establish the available-time clock semantics.

1. Create an operator-owned private directory outside Git (`chmod 700`).
2. Place the original raw file, normalized CSV, dated definitions JSON, operator
   grant and capture envelopes, and plan JSON there. Use the exact schemas in
   `research/contracts.py` and `tests/test_institutional_research.py`. Operator
   grant and capture envelopes have exactly `grant` or `capture` and `mac`;
   the MAC is HMAC-SHA256 over canonical JSON using an independently managed
   secret (32+ bytes). Signing is an operator attestation, **not** a vendor
   signature or substitute for data usage rights. No keys/data in Git or CI.
3. For the normalized CSV: price units are integer 1e-9 currency units, timestamps
   are integer nanoseconds, export ordinals contiguous from 1, venue receive and
   availability clocks separate, explicit quote/correction/withdraw/gap/heartbeat
   types. This is a Scorpion contract, not a claim that arbitrary DBN exports
   have this schema. Dated instrument mapping must be unambiguous.
4. Run with the pinned qualification environment:

```sh
python -m institutional.research.campaign --directory /private/scorpion-campaign \
  --plan plan.json --key-file operator.key --verify-gs
```

This admits exact signed bytes and rejects scope mismatches, malformed quantities,
clock regressions, invalid instrument identity, missing/extra rows and bad correction
lineage. Research clock is based on declared availability, not presumed local receive
time. Gaps latch a stream unavailable; withdrawal and stale quotes do not become
fictitious fills. Explicit capture gaps are not externally verified completeness.

- Replay is deterministic; simulated entries/exits must use strictly later available
  quotes and visible size. Unresolved round trips cannot be scored as zero.
- Tournament candidates are pre-registered; the training board is evaluated under
  triple fees. A single selected candidate is then measured on reserved holdout,
  with matched long/abstain controls, fixed latency and later-exit counterfactuals.
  These controls are descriptive, not corrected for multiple testing. A persistent
  local registry consumes a holdout before evaluation (including on crash), refuses
  overlapping previously studied intervals for the same dataset/stream and prohibits
  burn-and-retry in the same registry. It is not a cross-machine trust authority;
  deploy it under independent custody and reconcile across datasets/aliases.
- Derivatives twin uses European BSM and linear stocks/futures, analytic delta/gamma/
  vega and explicit stress scenarios; not actual broker/exchange margin, option
  surface calibration, margin offsets, American exercise or live position truth.
  A bounded deterministic joint/idiosyncratic matrix is available in `risk.py`.
- Dependency graph aligns log returns on the training grid and suppresses insufficient
  or constant-series correlations. Correlation is not causality. Alpha decay is
  disjoint block surveillance; it intentionally does not invent a half-life.
- Metamorphic checks test future-suffix invariance, fee monotonicity and visible
  capacity. Optional GS Quant verification checks actual admitted training segments
  against an independent numerical implementation.
- Compilation binds component hashes, enrollment and explicit non-promotion
  blockers into a content-addressed research bundle under mode 0600. The only
  standard output is restricted health metadata; retain private results locally.
  A digest is integrity evidence, not a signature or proof that a campaign ran.
  Existing execution policies and capital authority remain unchanged.

Synthetic regression tests exercise all components and a 2,000-candidate screening
run. No provider credentials, real market replay, authentic fills, profitability
or operational throughput claims are made by the fixture.

### Authenticated cross-system receipt

To produce a portable health envelope, add
`--health-key-file transport.key --health-out health.json` to the private campaign.
The transport key must differ from the admission key. The signed envelope contains
only receipt hash, status, count, issuer/time and explicit no-execution authority.
The portable consumer verifies MAC, digest, strict schema, freshness, deduplication
and rollback in a local inbox. Use private transport and an independently provisioned
transport secret on each consumer. No automatic networking, orders or signal routing.

## Frontier qualification extension

### Native DataBento decode and evidence qualification

The pinned official SDK and native DBN dependency now decode **DBN v3 MBP-1**
records from private local files (plain and single-frame Zstandard). The
independent framing check and DataFrame projection reconcile exact integer
prices, sizes, publisher/instrument IDs, event and receive clocks and sequence.
Bad clocks, unsupported snapshots/publisher-specific flags, truncated framing,
unresolved instrument definitions and unavailable top-of-book states are rejected
or marked explicitly unavailable. No external provider completeness/entitlement
or exchange timestamp agreement is asserted. Older DBN versions, other schemas
and concatenated compression frames are deliberately not admitted.

Using an operator-owned directory and reviewed dated definitions:

```sh
python -m institutional.research.native_dbn --directory /private/campaign \
  --raw capture.dbn.zst --definitions definitions.json --dataset GLBX.MDP3 \
  --delay-ns 1000000 --output normalized.csv
```

Sign the exact generated normalized, raw and definitions bytes using the existing
operator grant/capture workflow. The delay is a historical modeling assumption,
not observed client latency. Non-synthetic campaigns now require both native
row reconciliation and independently controlled enrollment; the old normalized
CSV-only path is deliberately insufficient. Native provider docs:
https://databento.com/docs/schemas/mbp-1 and
https://databento.com/docs/conventions/common-fields-enums-types.

### Central independent custody

Run the authority separately from workers:

```sh
python -m institutional.research.custody --directory /private/authority \
  --config authority.json --port 8765
```

Authority config keys: `authority_private_key` (raw Ed25519 private key filename),
`workers` (worker ID -> public key filename), `aliases` (list of dataset,
publisher, instrument, asset mappings). Map instrument aliases to the same
canonical economic identity under independent custody. The mapping digest is
frozen in the SQLite store; changing it requires explicit data migration. The
single-writer authority consumes holdout windows before scoring and rejects
overlap across mapped datasets, concurrent requests, replay and duplicate
completions. It is loopback only with bounded connections; to serve remote
workers, deploy a reviewed TLS/mTLS reverse proxy, private network ACL and
durable single-writer storage. No multi-host HA or production deployment is
claimed. Worker config keys: base, worker, private_key, authority_public_key.

```sh
python -m institutional.research.campaign --directory /private/campaign \
  --plan plan.json --key-file operator.key --native-delay-ns 1000000 \
  --authority-config worker.json --verify-gs
```

Reservation is consumed before computation; a crash does not permit a new
holdout attempt. Signed authority completion binds the finished bundle and is
stored separately. Local and central custody must be independently administered;
this cannot prevent deliberate analysis outside the sanctioned workflow.

### Additional research diagnostics

- Training familywise shared-block max-T bootstrap: fixed matched family,
  centered/shared resampling, budget and sample gates, explicit unresolved or
  degenerate abstention. It is a diagnostic under approximate block
  exchangeability assumptions, not independent significance or promotion.
- Quote-bounded implied vol: invert European marks, refuse stale inputs and
  economically unsupported quotes. No surface interpolation or actual
  venue-margin formula is claimed. Independent signed paper margin evidence can
  be compared with model scenario loss; it cannot relax risk policy.
- Signed prospective-window half-life: insufficient, overlapping, nonpositive
  or uncertain windows abstain. Log-linear descriptive fit and interval only
  under its assumptions. The signing party attests independent provenance.
- Matched synthetic storage comparison:
  `python -m institutional.research.storage_benchmark --rows 50000 --repeats 5 --arctic-nonproduction`.
  Compares exact result hashes and records timings; cache is not controlled,
  workload is synthetic, and ArcticDB use remains nonproduction only.

### Paper evidence and compounding intelligence

The post-campaign bridge consumes a private plan file with keys bundle, completion,
authority_public, broker_export, broker_public, intents, account, review,
review_public, candidate, proposal_private, max_age_ns, output.
All referenced names are private files under the campaign directory. Broker
export and independent review are **separate Ed25519 attestations**, and the
authority, broker observer, reviewer and proposal issuer keys must differ.
The broker export commits to the exact intent journal hash, expected paper
account/campaign, terminal broker orders, fill quantities, prices, fees and
completeness attestation. Every fill reconciles against one intent and actual
broker identity; cost is decimal arithmetic. No provider-signed evidence is
claimed. The review binds the selected candidate, campaign and reconciled
paper evidence and attests independent prospective verification. Zero fills or
unresolved orders do not enter the proposal loop.

```sh
python -m institutional.research.post_campaign --directory /private/campaign --plan post-plan.json
```

This closes an immutable one-use review into at most three bounded candidate
mutations and a detached RSI-compatible proposal packet. A separate RSI
institutional intake verifies chain, signature, replay and candidate bounds.
Every descendant needs fresh holdout; zero routing-mask or capital authority.
The post-campaign output is private and signed proposals may be transferred only
through operator-approved transport. The companion RSI revision is pinned in
the institutional CI. No actual broker credentials/calls or strategy promotion
were used in the native synthetic end-to-end test.

### Operational qualification extension

- Native MBP-10: use `--schema mbp-10` on the offline normalizer and
  `scorpion-normalized-mbp10-top-v1` on both the signed grant and capture.
  All ten bid/ask price, size and count levels are reconciled between native
  records and dataframe, then committed by a depth hash. Replay remains
  strictly top-of-book; no deeper fill, queue-position or completeness claim.
- Independent mTLS: use `tls` in authority and client configuration with
  `ca`, `certificate`, `private_key` filenames in their respective private
  directories. Provision separate server/client certificates from an
  operator-owned CA (server SAN must match client hostname). The authority
  still verifies signed worker requests independently of transport. The
  packaged systemd unit binds loopback by default. For remote workers use
  a private network with explicit firewall allowlist and a reviewed
  TLS-preserving forwarding path, or set the host to a private interface
  in a reviewed service override; do not expose to public Internet.
  Deploy and rotate private keys out of source control. The unit is a
  deployment template, not proof of an active service.
- Provider scope: `python -m institutional.research.provider_preflight
  --directory PRIVATE --config metadata.json --credential databento.key`
  estimates record count and cost only. Config fields: dataset, schema,
  symbols, start_ns, end_ns, max_rows, max_cost_usd. No downloads,
  exchange entitlements or purchases are implied by metadata success.
- `surface.calibrate` checks observed European quote bounds, parity, slope,
  convexity and matched calendar nodes; rejects unsupported or anomalous
  surfaces. `surface.interpolate` is a diagnostic within observed strike
  support only. It is not a global no-arbitrage fit or executable quote.
  American options require a separately qualified model. No exchange
  margin calibration is claimed.
- `operational_gate.evaluate` requires independently pinned, distinct
  Ed25519 keys for all eight controls and signed, scoped, expiring evidence
  references. It verifies attestations, not the external evidence itself.
  A positive result is not permission to trade. No real keys or broker
  data are included in tests. ArcticDB production use requires legal
  clearance for the specific pinned release or an authorized alternative;
  Goldman Marquee data requires separately granted credentials/rights.

### Compounding research frontier

The campaign now seals training-only execution counterfactual comparisons,
matched strategy interaction diagnostics, causal-clock volatility regime
transitions, and cross-asset spread-change lead/lag diagnostics. No results
alter the selected candidate, and withheld cases are not scored as zero.
The depth data remain observational; replay still uses top-of-book only.
The fixed cohort of up to 32 lexically ordered candidates avoids selecting
correlations from the best performers. Correlations are not causality.

Post-campaign closure runs the epistemic integrity assessment, rejecting
capture gaps, failed adversarial examination, and invalid component roots.
It computes paper cost diagnostics only from independently signed and
reconciled broker evidence. Quantity-weighted fill ratios and empirical
cost quantiles are not exchange margin, live execution guarantees or
contract-multiplier normalized returns. The upper envelope of independently
reviewed cohorts is withheld until the minimum cohort count is met.

Private memory CLI: `python -m institutional.research.intelligence_memory
--directory PRIVATE --keys roles.json append --review signed.json --report report.json
--max-age-ns 86400000000000`. The keys config maps campaign, paper-calibration,
quarantine, and release to distinct raw Ed25519 public-key files. The
review payload binds subject, evidence receipt, observation timestamp,
disposition, and prior quarantine receipt (null except release). All
records are append-only; pin the head externally and use `audit
--expected-root HASH` before relying on the database. A signed review
is an operator attestation, not independent proof of vendor completeness.
`snapshot --subject HASH --cutoff-ns NS --output snapshot.json` excludes
future evidence and suppresses quarantined subject details.
`execution_calibration.adaptive_history` pools quantities across distinct
reviewed campaign cohorts, excludes quarantined campaigns at cutoff, and
never grants live authority. `research_allocator.allocate_from_memory`
solves an exact bounded two-resource budget with conflict groups using
operator-declared utility; it requires a reviewed unquarantined reference
and never initiates experiments or paid data requests. Review evidence
must be separately scoped to fixture versus external research in
operator deployment; these APIs do not make an external completeness claim.
