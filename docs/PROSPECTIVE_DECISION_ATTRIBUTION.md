# Prospective counterfactual policy decomposition

A selection policy can outperform an equally delayed benchmark and still
underperform the original signal acted upon earlier. The settlement job now
enrolls a fixed attribution contract before an eligible predictive holdout
starts. A missed enrollment is visible; it cannot be retroactively recovered.

The scorer independently reruns the existing sealed prediction trial,
reconstructs each accepted pre-deadline durability receipt, obtains the
independently verified quote-grid cells (CROSS/250 ms and CROSS/5000 ms),
and confirms the exact prior score and receipt hash. These are hypothetical
quote-supported marks, not broker fills. Each policy value is clipped at
±50 bps before computing the differences.

For every eligible observable opportunity:
* fast: always follow the original side at 250 ms;
* delayed: always follow the same side at 5,000 ms;
* selective: follow at 5,000 ms only if the frozen prediction rule issues;
* delay effect = delayed - fast;
* selection effect = selective - delayed;
* joint effect = selective - fast.

A missing receipt is not an intentional abstention. An absent quote-cell
mark is not zero P&L. Enumerate jointly feasible shared unknown values,
including breakpoints at zero; this preserves cancellation (e.g. the
unobserved delayed mark cancels in the joint effect of known abstention).
Retain all opportunities and report bounded avoided losses, foregone gains,
and retrospective opportunity regret. Regret is diagnostic only and may
never select a per-signal execution policy. Aggregate equally across captured
sessions; require 60+ opportunities, five matched sessions, 90% joint
identification and sign robustness after removing any one session before a
descriptive benefit/deterioration status. No significance or economic
causality assertion is made.

The evidence room publishes exact enrollment/result/receipt linkage,
input commitment, validated session blocks and all bounded components.
No order, risk-limit or promotion authority changes. The timer uses one
canonical evidence.sqlite database, including predictive-health.

Run:
```sh
scorpion-compound-ops decision-attribution --lake /var/lib/scorpion-research/evidence.sqlite
```
