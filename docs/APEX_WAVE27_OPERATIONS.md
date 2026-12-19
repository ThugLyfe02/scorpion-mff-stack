# APEX XXVII — historical opportunity competition and evidence admission

This offline diagnostic tests whether a precommitted decision procedure
would have chosen a fixed paper-intent alternative or abstention from signed
historical declarations. It is not a live signal, trading advice, broker
adapter, execution or capital authorization. No economic edge is established.

## Design

Preseal the campaign hash, exact ordered nonoverlapping windows (full intent
roster), fixed forecaster/account/qualification/capture keys, delay/horizon
grid, native replay policy, execution stress and incremental round-trip fee
grid, four joint directional shock quadrants, gross and stress limits,
forecast freshness, positive selection hurdle, clip cap and deadline.
An exact preknown roster is a historical experimental design, not proof that
future signals were available. Claims use declared clocks, not trusted
timestamp service evidence.

A separate researcher signs a Wave XIX qualification for the strategy and seal.
The forecaster signs each window's complete baseline-net lower-score vector
before its decision clock and after all its intents' creation. The separate
account reviewer signs baseline gross micro-equivalent exposure and nonnegative
scenario loss vector before the window. These are declarations, not actual
positions or calibrated confidence intervals. Missing or stale input,
qualification expiry, or baseline risk excess blocks modeled selection.

Enumeration considers flat and one delay per intent, at most one candidate
per index family and source signal per window. Gross exposure and nonnegative
joint shock losses (including friction) are added to the declared baseline
without hedge credit. This intentionally rejects potentially valid hedges and
certain baskets; it is not a portfolio margin or actual funded-account model.
Each alternative's stated zero-stress baseline-net lower score is reduced
by the worst extra aggressive-cross stress (both sides) and extra round-trip
fee. Select the feasible combination maximizing the sum of these adjusted
scores, prefer fewer alternatives then stable identity on ties, and abstain
unless the score strictly exceeds the predeclared hurdle. No capture outcomes
are used during this selection calculation. An estimate is not itself alpha,
a probability, or an independently verified lower bound.

## Later replay and regret

Wave XXI's native BBO replay reconstructs every delay/stress variant using
explicit dated contracts, bounded endpoints, depth, quote-age and gap checks.
Additional fees are deducted once per round trip per contract. Its midpoint,
fee and spread/stress decomposition remains visible; no simulated fill
is claimed as a venue fill. Replay is independent per candidate and does not
model impact or queue priority. One per index family limits shared-book
double-counting but does not establish execution feasibility.

The historical comparator maximizes clipped modeled net over the same
risk-feasible roster per scenario, including flat. It has hindsight and is
not a realizable alternative strategy. Unknown path outcomes retain
[-clip,+clip] per alternative; known values are clipped for comparison only.
Regret bounds compare each candidate portfolio to the reconstructed selection
with shared alternatives cancelling exactly, then take the maximum lower
and upper difference. These are finite-roster clipped bounds, not future
return estimates, dollar loss limits or expected regret. An absent baseline
burden means no risk-feasible comparator can be established; scenarios are
omitted rather than invented. Baseline risk excess permits only no additional
exposure. Windows cannot overlap even at the longest delay and endpoint wait.

## Evidence admission

Recompute the tournament from original signed inputs and join an independently
signed prior Wave XVII closed-paper dossier for the same strategy, seal,
account and venue. Its campaign must precede this campaign; reviewer claims
and admission policy are pinned and the independent reviewers use distinct
keys from the four tournament producers. The prior dossier report hash and
signature are verified, not its raw broker journal re-read by this command.
The review requires full scenarios, no unresolved replay cells, adequate
windows and selected windows, a positive clipped-net lower bound across all
predeclared stress/fee cells, bounded worst clipped regret, and adequate,
recent prior paper completion and sampled drawdown. These are descriptive
criteria, not a statistically valid test or live qualification.

Regardless of results the report retains explicit unmet independent
live requirements (authenticated transport/entitlements, data validation,
account-specific risk review, external kill switch/recovery rehearsal,
out-of-sample economic validation and operator authorization).
No transition to execution is wired.

## Run

```bash
PYTHONPATH=src python -m scorpion.apex_wave27_cli tournament \
  --input tournament.json --input-sha256 INPUT_SHA256 \
  --trust trust.json --trust-sha256 TRUST_SHA256 --out tournament-report.json

PYTHONPATH=src python -m scorpion.apex_wave27_cli admission \
  --input admission.json --input-sha256 INPUT_SHA256 \
  --trust trust.json --trust-sha256 TRUST_SHA256 --out admission-report.json
```

Both inputs require authority RESEARCH_ONLY. Tournament fields: campaign,
protocol, seal, qualification, qualification_claim, forecasts (forecast/claim),
burdens (burden/claim), capture (segments/records/claim).
Admission fields: tournament (the same input minus authority),
prior_campaign, paper_dossier, policy, seal, research_review, paper_review.
The admission module does not depend on a user-supplied tournament output.
CLI inputs hash-pinned, exclusive private output, fsync. The research worker
also accepts fixed mode opportunity-tournament with a pinned historical
as_of_ms; admission intentionally remains outside the autonomous allowlist.
