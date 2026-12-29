# Unified review-only release evidence index

This index independently replays the mandatory 12-report roster from
Fastlane. It cross-checks the original five-report evidence bundle,
reproduces both bounded lifecycle transcripts (39,216 single-order and
31,864 cross-order cases), recomputes the benchmark report from raw
samples, and reproduces the reliability and synthetic witness archive
reviews. The final index includes each canonical report hash and the
declared candidate revision. Partial reports, cross-revision benchmark
mixes, inconsistent summaries and freshly detected lifecycle failures
are refused. Relative timing warnings remain advisory, not automatic
statistical claims or flaky CI exit gates.

The actual private regression archive is optional in CI and explicitly
marked NOT_SUPPLIED when absent. An operator can run:

```sh
PYTHONPATH=src python -m scorpion.hive_release_evidence_index \
  --directory /path/to/reports --revision "$CANDIDATE_REVISION" \
  --archive /private/path/witness.db --archive-head "$INDEPENDENT_HEAD"
```

A supplied archive must have an independently retained head, at least
one declared case, and no reproduced regression; otherwise index
generation fails. The index includes its head and review fingerprint,
not the private database or its content. This CLI runs in the candidate
checkout under independent operator control. CI uses the synthetic
fixture only; do not give CI broker credentials or private data.

The index is a review artifact, not a signed attestation, trusted
measurement-origin proof, source-revision authentication, or a grant of
deployment, training or trade authority. External evidence, market
profitability, authorized source connectivity, continuous operation and
paper reconciliation remain entirely separate qualifications. A stable
artifact hash does not make a compromised producer trustworthy.
