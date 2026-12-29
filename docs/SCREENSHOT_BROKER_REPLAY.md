# Screenshot decision quality and broker review (P0/P1)

## P0: exact broker handoff

`python -m scorpion.screenshot_broker_review --journal PATH --head SHA256
--evidence SHA256 --output NEW_PRIVATE_PATH --max-fee-cents INTEGER` uses only
the dedicated Alpaca paper account credentials in the environment and
`SCORPION_OPTIONS_ALPACA_PAPER_ACCOUNT` (operator-owned account pin). It checks
an externally declared screenshot in the CAS institutional journal, rejects
synthetic/revoked/expired evidence, builds the OCC identifier without rounding,
consults the existing read-only account and option contract probe, and shrinks
the quantity to the existing Options King 2%-of-equity / 30%-entry allocation,
buying power, fee-inclusive screenshot ceiling, and original quoted quantity.

The result is a private immutable review artifact, not a ledger reservation,
signed permit, actual fill, or live order. The source and quote services are
still required to be independently operated. A quote may expire during network
verification; this must result in abstention, not a stale order. The same
message-generation anchor as the text-call pathway is retained. The downstream
operator must reconcile duplicate text/image calls and reserve portfolio exposure.
An independent fresh execution permit, candidate expiry enforcement at broker
dispatch, and current quarantine-head validation are required before automating
that handoff; they must not be inferred from this artifact.

## P1: prospective matched execution learning

Register `scorpion.screenshot-replay-policy.v1` in the institutional memory
CLI after screenshot policy registration and before the first screenshot.
A separately provisioned Ed25519 replay key signs exact candidate-bound sampling
rosters. Each sample's event and knowledge timestamps must fall within the
frozen bucket; no late tick can enter an earlier decision. The roster is bounded
and contains exact bid/ask depth and quote IDs. Outcome signatures are verified
under a separate domain. The journal retains all admitted screenshots, including
abstentions, and counts unresolved candidate outcomes. Quarantine propagates
from source evidence, replay policy and replay quote IDs to results.

For each candidate the frozen comparison is:

* immediate touch: assumed entry at the original cap;
* wait touch: fixed discount, first qualifying observed ask within the frozen
  waiting window, assumed worse limit, not retrospectively optimal entry;
* abstention: zero exposure, zero hypothetical P&L.

At the fixed horizon the liquidation estimate is at the observed bid, with
round-trip maximum modeled fees. Insufficient observed exit depth means
unresolved, not zero profit/loss. Any touch is an assumption, never a verified
fill; the sample isn't a complete tape and it doesn't prove actual fill
probability, alpha, or independent trials. Status reports total cohort,
abstentions, pending and unusable outcomes, matched sums, UTC day grouping, and
a sample floor. The sample floor is **not** a promotion gate. Real-money
qualification additionally requires independent execution data, grouped
out-of-sample validation, uncertainty bounds, cost/latency calibration, coverage
and an operational kill switch.

## Production blockers

* Ben/Ryan: provision dedicated existing private host, rotated paper keys,
  separately pinned broker account and independent reviewer/service keys.
* Obtain authorized original message metadata and representative screenshots;
  upload-only screenshots do not establish original author or message time.
* Activate entitled option quote data and independent replay collector.
* Finish the execution-gate integration and run separately supervised external
  order lifecycle/exit/reconciliation tests before any live activation.
* Current scope: exact standard single-leg long options only, no OCR-driven
  strategy selection for spreads, futures, 0DTE or live execution.
