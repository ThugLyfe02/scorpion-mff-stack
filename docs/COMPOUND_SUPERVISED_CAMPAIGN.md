# Prospective compounding campaign: operator runbook

This system learns without trading. It has no broker client and does not change any
production execution gate. It is not a claim of profitability, live connectivity,
statistical significance, or institutional timestamp authentication.

## Inputs and policy

Use separate, authenticated, entitled local source adapters. The new observer
accepts newline-delimited JSON from stdin, with a fixed source name and event kind
specified by the operator. Do not expose this process to anonymous clients or replay
historical tapes into it. Its local receipt timestamp is not proof of exchange
timestamp authenticity. Historical captures remain HISTORICAL and cannot enroll.

Quote frame (values below are schema examples, not market observations):

    {"source_id":"provider-unique-seq","subject":"EXACT_CONTRACT_KEY","occurred":"2026-01-02T14:00:00+00:00","payload":{"bid":100,"ask":100.02,"bid_depth":10,"ask_depth":15}}

Signal frame has the same top-level fields. Payload can be empty or include
hypothetical_side (-1 or 1), hypothetical_size (positive integer), tick_size
(positive number). No broker fields, private message content, or orders are accepted.
Quotes must match the exact instrument identity, not an underlying proxy. Unknown
depth is null, never invented. Feed clocks must be monitored independently.

Set an operator-owned JSON policy, with signal_source, quote_source, code_hash
(the actual SHA-256 of the approved implementation), and optional bounded timing,
cost and quote-window settings from ResearchPolicy. The defaults are deliberately
simple engineering hypotheses, not optimized trading parameters. Changing policy
requires a new pipeline ID; existing observations are never re-labeled.

## Commands

    scorpion-compound --lake evidence.sqlite verify
    scorpion-compound --lake evidence.sqlite observe --source entitled-quotes --kind QUOTE
    scorpion-compound --lake evidence.sqlite observe --source approved-signals --kind SIGNAL
    scorpion-compound --lake evidence.sqlite supervise --pipeline pilot-001 --worker worker-a --policy policy.json --stop-file STOP_RESEARCH --iterations 1
    scorpion-compound --lake evidence.sqlite campaign-health --pipeline pilot-001

Pipe each appropriate adapter to its own observer. Configure a service manager to
restart on crash; use iterations 0 for continuous operation only after operator
review and staging. Creation of STOP_RESEARCH prevents the next polling iteration,
not an already-running transaction. Store the SQLite database in a durable local
volume, not shared network filesystem. Keep runtime and brokerage privileges
outside the observer/supervisor OS identity.

The supervisor reconstructs queue state from the verified ledger at startup.
A mismatch halts; do not repair by deleting evidence. Preserve database and WAL
using the lake backup command; independently retain heads and restore to a separate
path before comparing. An externally retained head protects against full-history
rewrites; local timestamps alone cannot establish when a result existed.

## Evidence semantics

- Every discovered eligible signal gets ENROLL and EXECUTION jobs; only
  precommitted cases get SCORE. Late, stale, invalid and missing inputs remain
  evidence. Dead or pending jobs remain visible in the campaign denominator.
- Baseline probability is 0.5 and challenger is a pinned, uncalibrated
  spread-normalized midpoint movement rule. Results are paired Brier scores by
  UTC day, not independent-trial significance, verified edge or P&L.
- The 35 execution scenarios model displayed liquidity, not queue position or
  actual fills. Full exit depth is needed for an economic value. An unknown
  quote, passive fill or exit does not become a profitable hypothetical trade.
- Research jobs use bounded leases, immutable transition history, retry budgets
  and transactional result + successor publication. An old worker cannot publish
  after another lease takes ownership. SQLite write contention or clock regression
  may halt rather than fabricate evidence.
- A shadow prediction committed after its enrollment deadline is unscored.
  Endpoint selection is the first received qualifying quote by a fixed receipt
  deadline. Later evidence cannot revise it.
- Treat an incomplete or tiny sample as incomplete. Report missingness and
  per-day paired loss together. A successful comparison creates no authority.

## Cross-repository transfer

    scorpion-compound --lake evidence.sqlite stock-cursor --stream stock-prod
    # Stock Finder: export-evidence-delta with exactly that after_sequence/after_hash
    scorpion-compound --lake evidence.sqlite import-stock-delta --stream stock-prod --exchange batch.json

Keep transport and source authentication separate from the chain integrity. The
source snapshot is historical and allowlisted; checkpoint and observations commit
atomically. Exact replay is harmless; a gap or fork is rejected. Retain both the
source and consumer anchors. No import is a live signal or a broker fill.
