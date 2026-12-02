# Aegis / Omega Prime: first offline milestone

No new runtime services or changes to execution permissions. Start with the
existing paper-assurance-case, paper-runtime-lab, paper-research-diagnostics,
paper-evidence-acquisition-plan and prospective qualification registry.

New commands:
- aegis-arena --plan PLAN --plan-sha256 PIN --tape TAPE --tape-sha256 PIN
  --as-of UTC --out REPORT
- aegis-record-attempt: same arguments plus --previous-sha256 HEAD, producing
  an immutable attempt receipt even on an input failure.
- aegis-search-attempts --receipts RECEIPT ... --head EXTERNAL_PIN --query TEXT

The plan schema scorpion.aegis-plan.v1 and tape schema scorpion.aegis-tape.v1
are defined in aegis_arena.py. A fixed contiguous exchange-session roster,
reference revision, costs, stress multipliers, minimum sessions and regimes,
comparison support, alpha and decay weight are pinned before evaluation.
Tape inputs are declared simulated open-to-close simple returns, prior-return
features, benchmark returns, spread costs, reference exposures and regime
labels. Times and bounds are checked but input authenticity and actual code
execution of the reference are NOT certified. All arms share a normalized
unit exposure cap; random strategies are not exactly exposure-matched.
HOLD is a daily re-established exposure, not a true persistent buy-and-hold.
Ablation labels describe comparisons, not proof that a component was removed.
This is not a tick simulator. No partial fills or market impact are invented.

The comparison is a clipped paired daily return difference. Missing days
receive full clipped support. The existing bounded confidence sequence is
reported under its conditional-mean assumptions, not as a stationary alpha
estimate; this simulator cannot prove those assumptions or registration
independence. The family budget is divided across every arm including
reference. No refund or winner promotion. Regime counts are coverage checks,
not regime-specific significance. Exponential weights are a descriptive
recency sensitivity, not an empirically estimated model lifespan. Costs
are a simple spread plus fee stress convention.

Receipt files use private exclusive atomic publication. Keep each exact
receipt and its latest SHA256 outside the experiment process. Search verifies
the entire supplied chain against that independently retained head. Local
hashes do not prevent an actor with custody of all files and pins from
rewriting history; the existing independent witness and prospective registry
remain separate. Unsubmitted experiments are not discoverable.

Next: bind recorded reference predictions to original sealed evidence,
prospectively signed manifests and independent holdouts; add matched exposure,
true portfolio accounting, native tick replay and component interventions.
Use the existing risk latch for stop authority; no new governor is authorized
to alter sizing. No autonomous paper or live execution is initiated here.
