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
