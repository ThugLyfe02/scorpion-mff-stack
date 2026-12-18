# Wave XVII — conditional statistical challenger and evidence convergence

The existing Wave XI CLI and sealed Wave XV/XVI research-agent task allowlist
now support `challenger`. The input common fields are plan, segments, records,
capture_claim, native_policy, size, policies, challenger, seal, review. The
challenger policy includes chronological complete sessions, a baseline arm,
sorted candidate arms, clip_cents, sorted block_sizes (including 1), and
minimum_nonzero_blocks. The custodian signs the exact family BEFORE the first
session using domain apex-challenger-seal; the independent researcher signs
the recomputed runner and integrity digest after the last session in domain
apex-challenger-review. As elsewhere, signed timestamps are not independently
authenticated clocks.

Each contrast uses the candidate minus baseline net modeled cents at matched
dated symbol and entry quantity, also matched to zero-delay exposure. Missing
or unverified observations remain unknown. Aggregate clipped contrast bounds
include every signal and underlying; unknowns retain the complete [-clip,clip]
range. Contiguous predeclared session blocks (including final shorter block)
are challenged using an exact one-sided sign test conditional on independent,
symmetric nonzero block signs under the null. Independence and symmetry are
not established; changing block size is sensitivity analysis, not a cure for
serial dependence. Zero blocks do not contribute to the conditional sign
test. Incomplete or too-small blocks cause abstention, with p=1 used only for
Holm adjustment. Holm is applied over the entire candidate/delay/stress/block
family; this does not account for undisclosed or prior experiments.

Delay grid diagnostics compare bounds on the same candidate-minus-baseline
contrast with half the positive zero-delay bound. Possible crossing:
lower(delay) <= upper(0)/2. Certain crossing within this clipped finite-roster
estimand: upper(delay) <= lower(0)/2. They are not estimated alpha half-lives,
interpolated transition times, or evidence of monotonic decay. Underlying
breakdowns are not portfolio correlation, factor hedging or diversification.

The agent also dispatches the existing offline monitor, experiment-ledger,
and gap-calibration modes using the corresponding Wave VI/XIV private input
schemas. For gap-calibration, direct private SQLite journal filenames must be
within the explicit task input root; the Wave XIV adapter reconstructs the
gap from each actual journal rather than trusting an imported summary.
External account/provider observation and signed claims remain prerequisites.
No acquisition, provider network connection, live venue alteration, paper
order, promotion or parameter update is enabled by this work. A monitor
alert remains a human review request. Gap calibration is modeled versus
reconciled paper, never a live cost model. Agent work units are declared
rather than measured resource costs; existing Wave XVI anchor constraints
remain unchanged.

Do not use this module as a strategy approval test. A conditional p-value
even below a chosen threshold does not demonstrate live profitability.
