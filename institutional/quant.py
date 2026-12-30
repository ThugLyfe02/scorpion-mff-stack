"""Independent numerical verification of local GS Quant analytics."""
import math
import statistics
import sys
from pathlib import Path
from .evidence import digest
from .sources import ROOT, verify_sources


def reference(prices):
    if len(prices) < 3 or any(type(p) not in (int, float) or not math.isfinite(p) or p <= 0 for p in prices):
        raise ValueError("at least three finite positive prices are required")
    returns = [b / a - 1 for a, b in zip(prices, prices[1:])]
    if not all(math.isfinite(r) for r in returns):
        raise ValueError("nonfinite return")
    return returns, statistics.mean(returns), statistics.stdev(returns)


def analyze(ledger, key, *, gs=False, root=ROOT):
    snapshot = ledger.load(key)
    prices = [row[2] for row in snapshot["rows"]]
    returns, mean, stdev = reference(prices)
    report = {"schema": 1, "scope": "synthetic-only", "snapshot": key,
              "observations": len(prices), "mean_return": mean, "sample_std": stdev,
              "engine": "python-independent-reference", "gs_verified": False,
              "execution_authority": False}
    if gs:
        pins = verify_sources(root)
        vendor = Path(root) / "vendor/gs-quant"
        sys.path.insert(0, str(vendor))
        import gs_quant
        import pandas as pd
        from gs_quant.timeseries.econometrics import returns as gs_returns
        from gs_quant.timeseries.statistics import mean as gs_mean, std as gs_std
        from gs_quant.timeseries.helper import Window
        if not Path(gs_quant.__file__).resolve().is_relative_to(vendor.resolve()):
            raise RuntimeError("GS Quant import is not from the verified source tree")
        series = pd.Series(prices, index=pd.to_datetime([r[0] for r in snapshot["rows"]], unit="us", utc=True))
        result = gs_returns(series).dropna()
        if len(result) != len(returns) or not all(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for a, b in zip(result, returns)):
            raise RuntimeError("GS Quant return disagreement")
        window = Window(len(returns), 0)
        for actual, expected in [(gs_mean(result, window).iloc[-1], mean), (gs_std(result, window).iloc[-1], stdev)]:
            if not math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12):
                raise RuntimeError("GS Quant statistic disagreement")
        report.update(engine="gs-quant+independent-reference", gs_verified=True, gs_commit=pins["gs-quant"])
    report["receipt"] = digest(report)
    return report
