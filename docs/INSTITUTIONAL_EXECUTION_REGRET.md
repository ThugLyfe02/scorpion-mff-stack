# P0 execution regret and cost-aware paper qualification

Research-only extension of the signed execution-memory and reviewed capture
journal. It reuses an admitted parent observation; this is not a new independent
sample. No broker order submission, simulated market impact, or actual P&L claim.

## Workflow

1. Register the existing execution-memory plan first. Before its first decision
   and before any finalized observation, register one `scorpion.execution-regret-plan.v1`.
   Include the parent memory plan digest, declared freeze, two to five ordered
   distinct signed delay offsets (ns, including zero), an independent reviewer
   public key, maximum mean cost ppm, and maximum worst modeled regret ppm.
   Delay plus offset and wait minus offset must remain valid: every alternative
   has the same terminal horizon, quantity, side, limit, fee assumption and mode.
2. Finalize the parent using its existing signed observer and archive review.
   The existing broker identity, terminal order, source-reuse and capture checks
   still apply. No second regret plan can be registered for that parent.
3. Run `scorpion.execution-regret-preview-input.v1` with research authority,
   regret plan digest, original capture source roster, and replay as-of clock.
   The CLI reads each capture once at original calibration time using the signed
   journal snapshot and externally supplied head; the zero-offset replay digest
   must match the original calibration on every case. Different capture data or
   head cannot silently replace that input. Replays are bounded in work.
4. The fourth reviewer signs a domain-separated review containing schema
   `scorpion.execution-regret-review.v1`, report digest, review time, and
   decision `ADMIT_RESEARCH_DIAGNOSTIC`. The reviewer key must differ from the
   parent supervisor, observer, archive reviewer and capture keys (the latter
   conflict is checked during CLI replay).
5. Submit the same preview manifest as `scorpion.execution-regret-finalize-input.v1`
   plus review and signature. The CLI recomputes the report from the capture
   before appending. The journal re-verifies parent signatures, recomputes the
   economic arithmetic from compact signed derived evidence, verifies the
   review, and consumes the result once. A later journal scan does not reread
   raw external capture files: that trust boundary is the signed reviewer.
   Retain the original licensed capture archive privately for independent replay.

## Cost accounting

Let Q be desired quantity, q observed or modeled executed quantity, N be
execution price times executed quantity, M0 the decision displayed midpoint,
MT the common terminal displayed midpoint, s=+1 for buy/-1 for sell, f the
frozen assumed fee per unit. Cost in parts per million of decision notional is:

    C = 1e6 * [s*(N-q*M0) + s*(Q-q)*(MT-M0) + q*f] / (Q*M0)

The three exact rational terms separately identify filled implementation
shortfall, the unfilled opportunity mark, and declared fees. Unfilled orders
are not removed. Negative values indicate favorable relative marks, not profit.
Costs normalize per case by decision notional, then average equally by case,
not by dollars or portfolio exposure. No multiplier, currency conversion,
market impact, actual fees, or realized portfolio return is inferred.

The decision and terminal marks are from strictly earlier *review-available*
book events. Equal-clock events, late pre-cutoff messages, reset in the case
window, stale or crossed/incomplete touch cause mark abstention. The age bound
is the normalized stream's most recent event, not a venue latency SLA.

The same economic formula evaluates original displayed depth and predeclared
delays. Passive variants carry two queue cancellation-credit assumptions;
aggressive variants use the exact modeled displayed-level notional. Positive
paper-minus-modeled cost means the declared paper result had higher modeled
cost. These are sensitivity comparisons, not attainable counterfactual fills
or causal effects. Means and worst values are withheld if any original case,
mark, variant or required calibration evidence is missing, or fewer than five
cases are comparable. Every alternative's regret interval remains visible;
no best-case selection. Threshold success only warrants research review.

## External boundaries

The capture signature validates the normalized review chain, not vendor
authenticity or licensing. The observer signature is not broker authentication.
No cash flow, actual market fills, actual costs, profitability or independent
statistical inference are certified. Live and paper routing remain separate
authority boundaries. Actual licensed capture, supervised external paper
observations and independent timestamp/reviewer custody must still be arranged.
