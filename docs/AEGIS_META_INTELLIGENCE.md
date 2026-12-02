# Aegis meta-intelligence operator guide

These commands are offline research/rehearsal only, not approval to trade.
Use a new output path for each command; existing artifacts are never replaced.
Retain original inputs, SHA-256 pins and outputs in separate operator custody.

| Command | Input | Evidence produced |
| --- | --- | --- |
| aegis-mirage | fixed synthetic fixture roster | validator exact findings and mutation regression fingerprints |
| aegis-foundry | fixed 32-combination synthetic stream-gate matrix | expected vs actual readiness and minimal failing fault sets |
| aegis-axiom | pinned graph, cutoff, optional before cutoff | dependency quarantine and timeline differences |
| aegis-ghost | pinned capability manifest and graph | unavailable or quarantined dependency list per capability |
| aegis-omega | pinned research questions and graph | budget-constrained modeled decision-value proposals |
| aegis-court | pinned forecast and outcome roster | Brier bounds and paired comparison |
| aegis-hydra | pinned challenge commitments and responses | frozen validator comparison |
| aegis-parallax | pinned forecasts from four declared lenses | disagreement diagnostics |

## Rehearsal

```sh
python -m scorpion aegis-mirage --out mirage.json
python -m scorpion aegis-foundry --out foundry.json
```

Foundry enumerates all subsets of fill race, disconnect/reconnect, stale
snapshot, absent order and uncleared REST state. Each starts with a dirty
stream gate and a partial-fill hint. It checks both the reconciliation
return value and the actual readiness state. One clean combination is
expected to admit; the other 31 are expected to block. This is not a full
market or infrastructure simulator. It does not prove safety for previously
clean gates, actual venue behavior, liquidity changes or unmodeled schedules.

Ghost's input schema is scorpion.ghost.v1 with authority RESEARCH_ONLY and
a capabilities array of unique names and nonempty dependency digest lists.
It rebuilds Axiom rather than trusting a caller-supplied report. Unknown or
quarantined dependencies produce SUSPENDED. Other capabilities remain
REVIEW_REQUIRED; this is a report, not infrastructure enforcement.

Omega uses a declared beta-binomial decision model and a greedy budget
heuristic. It does not certify the source of counts, predict actual research
ROI, establish independence between experiments, or allocate real compute.

All results are research-only. Real source authenticity, independent role
custody, holdout secrecy, and external supervised paper trading remain
separate requirements. No command grants order, promotion or deployment
authority.
