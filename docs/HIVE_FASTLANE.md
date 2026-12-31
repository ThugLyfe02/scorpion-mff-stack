# HIVE fast qualification lane

This is an independent, credential-free CI workflow for offline synthetic
research and lifecycle review. It runs the standard-library regression subset
and the 61-check qualification harness without installing the trading stack.
The original full CI job remains unchanged and is still necessary.

PR changes trigger the lane. A manual dispatch and a daily 04:23 UTC schedule
are declared, but schedules run only from the default branch, after this
workflow is present there and Actions scheduling is enabled. A draft PR does
not itself activate the daily schedule. GitHub may delay scheduled runs.

New revisions cancel older runs for the same PR/ref. Job timeout is five
minutes. The workflow grants read-only repository permissions, disables
persisted checkout credentials, reads no provider secrets, and retains test
logs plus deterministic synthetic reports for 30 days even when tests fail.
A failed step remains a failed workflow; artifact upload cannot waive it.
No external data collection, brokerage connection or order submission occurs.

Run the same regression lane locally:

```sh
PYTHONPATH=src:tests python -m unittest -v \
  test_hive_paper_audit test_hive_counterfactual \
  test_hive_qualification test_hive_offline_review
PYTHONPATH=src python -m scorpion.hive_qualification
```

A successful lane establishes only synthetic verification. It is not a live
health monitor, source authorization, external service readiness, market
performance certification, or a substitute for full CI.
