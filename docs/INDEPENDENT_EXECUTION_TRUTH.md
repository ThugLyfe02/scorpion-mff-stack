# Independent execution truth and adverse-condition twin

The settlement verifier already reproduces the original float execution kernel. That
does not rule out a shared kernel defect. The follow-on oracle uses independently
implemented Decimal arithmetic and binary receipt-time as-of selection to audit all
35 cells of each modeled opportunity in a sealed registration. It compares status,
limit, entry and exit support, quote identity, shortfall and economic value. It
preserves exact discrete values and uses 1e-8 absolute / 1e-10 relative comparison
tolerance for floating-point outputs. Borderline crossing differences are not hidden.
This is software-diversity verification, not organizationally independent validation.

The independent quote selection is bound to the original subject, authorized source,
capture window, output sequence, settlement deadline and quote-ID commitment. A
campaign with no modeled grids produces insufficient support. Partial coverage is
explicit: matching the modeled subset does not qualify execution or the campaign.
Missing outputs/invalid inputs remain part of the denominator. A divergence retains
its hashed witness commitment and field-level failure signatures permanently.
No later test can replace the original audit.

The digital twin evaluates a fixed CROSS/250ms benchmark in seven predetermined
shocks: +2/+5 bps fee per side, half/zero displayed depth, +100/+500ms quote
availability delay, and the combined +5 bps/half depth/+500ms condition. It does not
modify the input history or select the best action ex post. A shock can remove
support but cannot manufacture a fill. Paired deltas are clipped at +/-50 bps;
unknown scenarios contribute +/-50 bounds to session-balanced interval endpoints.
These are sensitivity bounds on the clipped modeled delta, not confidence
intervals, unconstrained losses, market-impact estimates, or observed P&L.
A divergent grid has unknown stress results rather than suppressing the opportunity.

Run `scorpion-compound-ops execution-truth --lake /path/to/evidence.sqlite --limit 10`.
The existing research settlement service calls this after registered settlement.
Each eligible registration is audited once in the append-only RESEARCH journal on the
same durable lake. A version-pinned historical verifier is reported as blocked and
requires its exact archived code; it cannot starve compatible reports. Integrity
failures stop the command rather than being silently certified. A second audit of the
same registration must reproduce byte-equivalent evidence; changed code requires
archived reproduction. Evidence room inventory exposes counts rather than raw quotes,
signal identities or price data. Counts are campaign-level, not unique opportunities
across overlapping campaigns.

The timer must actually be installed, the data feeds entitled, and the observed
campaigns populated before this produces longitudinal market evidence. No real
orders, fill probability estimates, promotion, external timestamping, or broker
reconciliation are provided by this module.
