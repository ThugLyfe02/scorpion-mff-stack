# Options King supervised paper campaign: admission boundary

This is an additive campaign, not a modification of the frozen forward-shares
rules. This PR does not authenticate any market-data or brokerage account,
submit orders, deploy a receiver, or confer execution authority.

## Policy and architecture

- Owner-approved feed only: venue/author identifiers are filters, not proof of
  authorization. Use a separately provisioned, administrator-approved bot or
  publisher interface. Never use a personal user token, browser session,
  unofficial channel extraction or unauthorized redistribution.
- Capture into a dedicated campaign database using existing
  `append_raw_with_receipt` and the store initialization, never the forward-shares
  production queue. Preserve source/receipt/edit timestamps and revision IDs.
  The admission wrapper accepts an injected receipt writer; its deduplication
  and durability remain the existing writer's responsibility.
- Options King only; allowlisted signal authors; reject stale/newly received
  same-day or expired entries and incomplete contracts. Capture and proposal
  admission are intentionally separate operations.
- Freeze equity per call generation and reserve 2% across 30% initial, 40% dip,
  30% re-entry. Only whole, long standard 100-multiplier options contracts
  are modeled, subject to verified contract metadata and fee-inclusive
  reservations. The dip reference is the verified initial fill and a 15% decline;
  never infer it from an unauthenticated alert. Re-entry needs explicit review.
- Follow caller trim/exit after unambiguous position-generation association.
  Round half-trims down; single/odd lots require operator review.
  Intraday flatten begins five minutes before verified regular market close
  (normally 15:55 ET); only explicit swing classification permits overnight
  holds. No strategy hard stop is added to the requested options baseline.
- Independent exposure limits, pending-order reservation, reconciliation and
  operational safety latch are essential before paper submission.
- QQQ/SPY directional entries produce research candidates for MNQ/MES. APEX
  performs contract-window resolution, tick economics and causal analysis.
  Do not convert an unknown or volatility thesis into directional futures.
  No automatic contract sizing or futures order submission. ES/NQ may be
  evaluated in existing paired APEX experiments. Same-direction futures
  amplify exposure, never assume diversification; separately review aggregate
  exposure and approved futures margin and loss policy.

## Existing dependencies and gap

`paper_venue.AlpacaEquityPaperVenue` explicitly rejects options; do not weaken
its equity validation or reuse its account. The new account-admission check is
pure validation of a supplied paper-origin response, not authentication.
A separate options adapter must qualify contract identity, multiplier, expiry,
step sizing, submitted/fill/cancel state, position intent, no duplicate sends,
independent reconciliation, restart recovery and approved account binding.
A broker-specific futures paper adapter must separately prove the same.
Do not mix options, equity and futures account identifiers or credentials.

## Operator access checklist

Privately provision separate paper accounts/credentials; no secrets, source
messages, account identifiers or private data in Git (this repo is public).
Confirm Alpaca paper account ID and active/approved Level 3 trading privately;
provide market-data entitlement and lawful use, authorized publisher or bot
grant with a permitted channel and caller allowlist, independent future paper
venue and simulator/API permission, dated CME contract metadata, approved
option and futures exposure limits, and independently supervised activation.

No live brokerage endpoint and no real orders. CI uses synthetic fixtures.

## Qualification

Run `python -m pytest tests/test_options_king_campaign.py` along with existing
ruff, mypy, pytest, paper-runtime and APEX checks. Local focused tests alone
do not prove the full stack, external paper or independent reconciliation.
