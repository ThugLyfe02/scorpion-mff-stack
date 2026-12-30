"""Verify admitted training returns with actual pinned GS Quant source."""
from __future__ import annotations
import math
import sys
from pathlib import Path

from institutional.evidence import digest
from institutional.quant import reference
from institutional.sources import ROOT, verify_sources
from .replay import Replay


def verify_training(rows, stream, protocol, root=ROOT):
    # Never bridge a missing or withdrawn quote by inventing an adjacent return.
    panel = Replay(rows).panel((stream,), range(protocol.start_ns, protocol.split_ns, protocol.grid_ns),
                               protocol.max_age_ns)
    runs, current = [], []
    for moment, quotes in panel:
        book = quotes[stream]
        if book.quote is None:
            if len(current)>=3:
                runs.append(current)
            current=[]
        else:
            current.append((moment,book.quote.midpoint))
    if len(current)>=3:
        runs.append(current)
    if not runs:
        raise ValueError("GS cross-check has no contiguous training segment")
    pins=verify_sources(root)
    vendor=Path(root)/"vendor/gs-quant"
    sys.path.insert(0,str(vendor))
    import gs_quant
    import pandas as pd
    from gs_quant.timeseries.econometrics import returns
    from gs_quant.timeseries.statistics import mean, std
    from gs_quant.timeseries.helper import Window
    if not Path(gs_quant.__file__).resolve().is_relative_to(vendor.resolve()):
        raise RuntimeError("unverified GS Quant import")
    for run in runs:
        values=[v for _,v in run]
        expected,m,s=reference(values)
        series=pd.Series(values,index=pd.to_datetime([t for t,_ in run],unit="ns",utc=True))
        actual=returns(series).dropna()
        if len(actual)!=len(expected) or any(not math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-12)
                                              for a,b in zip(actual,expected)):
            raise RuntimeError("GS return disagreement")
        window=Window(len(expected),0)
        if not (math.isclose(mean(actual,window).iloc[-1],m,rel_tol=1e-9,abs_tol=1e-12)
                and math.isclose(std(actual,window).iloc[-1],s,rel_tol=1e-9,abs_tol=1e-12)):
            raise RuntimeError("GS moment disagreement")
    report={"scope":"training-only","gs_commit":pins["gs-quant"],"segments":len(runs),
            "returns_verified":sum(len(r)-1 for r in runs), "evidence":digest(runs),
            "execution_authority":False}
    report["receipt"]=digest(report)
    return report
