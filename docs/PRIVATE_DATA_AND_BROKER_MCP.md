# Private Databento and independent Alpaca paper observation

## Private MCP runtime

Install the `private-mcp` extra on a dedicated research process, not an order
worker. Its only secret is a rotated Databento key injected into its process
environment by the operator's private secret store. Never copy credentials
into the example MCP manifest, repo, prompts or CLI arguments.

    pip install '.[private-mcp]'
    python -m scorpion.private_databento_mcp

The standard MCP Python SDK serves over stdin/stdout only. There is no TCP
listener, public address, automatic ChatGPT connection, or web deployment.
Use `deploy/mcp/databento.example.json` with a trusted local MCP client, and
arrange secret injection into the child process. A remote ChatGPT custom
connector would require a separately reviewed authenticated gateway; do not
publish this stdio process or expose a Databento key to clients.

Four registered tools: capabilities, catalog, dataset and estimate. The
allowlist covers OPRA.PILLAR, GLBX.MDP3, XNAS.ITCH, DBEQ.BASIC. Estimate
requests are explicit numeric instrument IDs (1–8), UTC timestamps no more
than 24 hours apart, known schemas, and no future ranges. The standard
transport is fixed to the official historical metadata origin, refuses
redirects, ignores ambient proxies and cannot address time-series or batch
purchase endpoints. The MCP cannot download or stream market records, submit
orders, read credentials, choose arbitrary URLs or execute shell commands.

Default session limits: 60 attempted metadata calls, $30 aggregate estimated
historical cost, 1 GB estimated billable bytes and 10 million estimated
records per request. Cost is rounded upward to micro-USD. A quoted cost
above the cap stops subsequent size/count requests; failed calls count.
These are metadata workload/estimate restrictions, not a global provider
billing ledger. The permitted acquisition spend from this MCP is **zero**:
there is no purchase operation. The existing separately signed APEX acquisition
pipeline remains the only route for approved variable-billing acquisition.
No catalog or historical range response proves live OPRA/CME/XNAS licensing.
The operator must verify live-feed contractual entitlement separately.

## Connected Alpaca plugin evidence

The ChatGPT Alpaca Paper Trading connection has its own authorization/session
and is not a secret or transport that can be borrowed by a deployed Scorpion
process. Use the plugin exclusively as a second read channel during this
campaign. Do not use its order or configuration tools to bypass the existing
signed one-shot operator, durable ambiguity state, or safety latch.

The review-only observer CLI compares independently captured native and
plugin snapshots of account, full orders and positions. Input envelope:
`observed_at` (aware UTC), `account` (raw provider account dictionary),
`orders` and `positions` (complete bounded lists). Save each input privately
and retain independent SHA256 digests. The comparator checks freshness, exact
account ID if present, options permission/status and money fields, plus each
order and inventory identity. It reports only match booleans and blockers.
An account ID redacted by the plugin cannot be guessed from equal balances.
Different order history also blocks equivalence. Hash pins are integrity
checks, not proof that the input came from the plugin; operator provenance
and exclusive account control remain required.

    python -m scorpion.paper_observer_bridge \
      --native /private/native-view.json --native-sha256 PIN \
      --plugin /private/plugin-view.json --plugin-sha256 PIN \
      --out /private/observer-review.json

## Options stream supervisor

With the reviewed options-only account, private ledger, separate latch,
WAL-fixed runtime and dedicated secret environment, the operator can run:

    python -m scorpion.options_paper_monitor \
      --ledger /private/options.db --latch /private/options-latch.db \
      --account-pin ACCOUNT_ID --portfolio-cap-cents APPROVED_CAP \
      --duration-seconds 3600 --out /private/monitor-report.json

The bounded monitor authenticates and subscribes to trade_updates using
dedicated options paper credentials. Supported single-leg order events are
hints only; exact independently fetched REST order evidence must be at least
as recent and agree on identity/economics before the ledger accepts it.
Foreign, unsupported, inconsistent or lagging events, transport faults or
monitor shutdown trip the options safety latch. The monitor never arms that
latch or sends, retries, cancels or flattens an order. Emergency broker
actions while latched require the independent operator. This is a supervised
bounded process, not a 24/7 deployment or a mandatory heartbeat lease in the
dispatcher. An operator must provide independent supervision for execution
and independently verify complete account reconciliation and clock sync.
The existing signed dispatcher performs its own full roster reconciliation.

## Qualification

CI exercises actual SDK MCP stdio initialize/list/call against a synthetic
metadata service, route refusal, bounded estimation, secret redaction, observer
disagreement and account-ID refusal, WebSocket hint/REST conflict, and latch
trips. No paid acquisition, real paper execution, external fill, or live
trading is performed by tests. No key is committed or stored by the MCP.
