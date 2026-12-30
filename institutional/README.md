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
