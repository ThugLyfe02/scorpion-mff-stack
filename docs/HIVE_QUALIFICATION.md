# HIVE qualification harness

A single dependency-free Python entrypoint runs eight groups of fixed synthetic
assertions. It does not read Discord, credentials, market feeds, broker state,
or private archives. It does not run an agent or submit an order.

```sh
python -m scorpion.hive_qualification
```

The command emits one deterministic JSON report and returns nonzero on a
failed check. GitHub CI retains the JSON alongside existing rehearsal evidence.
The digest identifies the canonical assertions, not a signed external audit.

| Group | Purpose | Checks |
| --- | --- | ---: |
| CIRCUIT | All combinations of declarative synthetic lab scope flags | 16 |
| PARALLAX | Terminal snapshot match, absence and disagreement | 3 |
| TEMPEST | All cancellation orderings, gaps, overfills, interruption, retry | 28 |
| CHRONOS_X | Fixed delay marks and missing observation | 3 |
| SPECTRUM | Fixed synthetic cohort denominators, suppression of incomplete means | 2 |
| ECHO | Matched comparison and incomplete pair | 2 |
| NEMESIS | Combined adverse spread/fee, thin size, delayed receipt | 3 |
| FOUNDRY | Stable regression identities and passing-case exclusion | 4 |

Total: 61. No timing or randomness enters the report digest. All fixtures
are fixed in source and replayable. A regression identifier is a deterministic
review reference, not an automatic patch, or external alert.

The harness calls existing pure research and lifecycle functions rather than
duplicating them. Cohort summaries use complete fixed groups, not a changing
selection of favorable observations. Quotes are modeled marks, not fills.
CIRCUIT exercises the declared lab policy; it does not attest host sandboxing.
TEMPEST uses transcripts rather than actual process crashes or broker outages.
The report explicitly marks external readiness NOT_TESTED and authority
SYNTHETIC_REVIEW_ONLY. Passing cannot authorize execution, prove profitability
or establish entitlement to any third-party data source.
