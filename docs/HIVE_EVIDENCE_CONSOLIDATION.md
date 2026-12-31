# HIVE evidence consolidation and path-risk review

This complements existing institutional research, licensing, calibration,
and evidence-vault modules. It is not a substitute for them.

## Portfolio path evidence

`hive_path_risk.drawdown` evaluates a frozen ordered cashflow-adjusted
nonnegative equity series, computes exact maximum dollar and relative
drawdown, and suppresses both when any mark is missing. It refuses
duplicate timestamps or a mismatched roster. It does not adjust cash
flows itself or support bankrupt/negative-equity paths.

`scenario_pnl` evaluates separately supplied reprices of a fixed instrument
roster using signed quantities and integer multipliers. Unlike a linear
shock, reprices may reflect nonlinear instrument values, but this function
does not itself price an option or estimate liquidity/margin. Missing
reprices suppress the aggregate. Gross adverse component losses remain
visible even where other components offset them.

## Cross-report verification

Fastlane produces five synthetic reports: fixed qualification, generated
replay, chronological research, path risk, and release-review manifest.
The bundle step independently reruns the offline routines, requires exact
canonical equality for deterministic outputs, validates the manifest hash,
timing measurements and budget, and compares all remaining release fields
against a fresh reproduction for the expected revision label. It retains
content digests of all five reports.

```sh
PYTHONPATH=src python -m scorpion.hive_fastlane_bundle \
  --directory . --revision EXPECTED_40_HEX_REVISION
```

A missing, malformed, duplicate-key, rehashed false or mismatched report
fails the check. This verifies reproduction against the current local
source, not independent trust in the source code, runner or revision claim.
The bundle does not attest data rights, broker origin, market performance,
operating environment or release authority. It neither collects external
data nor places orders. Actual fills and licensed historical data must
be independently obtained and reviewed outside this synthetic harness.
