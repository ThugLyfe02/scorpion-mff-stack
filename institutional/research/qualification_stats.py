"""Familywise training diagnostics and prospective alpha decay estimation.

The bootstrap resamples shared chronological blocks across candidate columns,
preserving cross-candidate dependence. It is not an independent holdout.
"""
from __future__ import annotations
import math
import random
import statistics
from institutional.evidence import digest
from .contracts import integer, finite_number


def familywise_training(matrix, *, block_size=5, draws=999, seed=17):
    import numpy as np
    # Complete matched blocks only. Do not silently drop unresolved fills.
    if not isinstance(matrix,dict) or not 1<=len(matrix)<=10000:
        raise ValueError("registered family bound")
    names=sorted(matrix)
    n=len(matrix[names[0]])
    integer(n,1,100_000)
    integer(block_size,1,100)
    integer(draws,99,19999)
    integer(seed,0,2**32-1)
    if any(len(matrix[k])!=n for k in names) or len(names)*n>5_000_000:
        raise ValueError("matched research matrix bound")
    if any(v is None for k in names for v in matrix[k]):
        return {"status":"WITHHELD_UNRESOLVED", "adjusted_p_values":None,"execution_authority":False}
    x=np.asarray([matrix[k] for k in names],dtype=np.float64)
    if not np.isfinite(x).all():
        raise ValueError("nonfinite research outcome")
    blocks=n//block_size
    if blocks<20 or draws*blocks*len(names)>250_000_000:
        return {"status":"WITHHELD_INSUFFICIENT_BLOCKS_OR_BUDGET","blocks":blocks,
                "adjusted_p_values":None,"execution_authority":False}
    values=x[:,:blocks*block_size].reshape(len(names),blocks,block_size).mean(axis=2)
    mean=values.mean(axis=1)
    std=values.std(axis=1,ddof=1)
    valid=std>1e-12
    if not valid.any():
        return {"status":"WITHHELD_DEGENERATE","blocks":blocks,"adjusted_p_values":None,
                "execution_authority":False}
    observed=np.zeros(len(names))
    observed[valid]=mean[valid]/std[valid]*math.sqrt(blocks)
    centered=values-mean[:,None]
    exceed=np.zeros(len(names),dtype=np.int64)
    rng=np.random.default_rng(seed)
    # Shared resampling of nonoverlapping centered blocks; max-T correction.
    # Dependence across blocks or nonstationary returns can invalidate inference.
    for _ in range(draws):
        indices=rng.integers(0,blocks,size=blocks)
        means=centered[:,indices].mean(axis=1)
        null_max=float(np.max(means[valid]/std[valid]*math.sqrt(blocks)))
        exceed[valid]+=null_max>=observed[valid]
    p={name:float((exceed[i]+1)/(draws+1)) if valid[i] else None for i,name in enumerate(names)}
    report={"status":"TRAINING_DIAGNOSTIC_ONLY","blocks":blocks,"discarded":n-blocks*block_size,
            "draws":draws,"seed":seed,"adjusted_p_values":p,
            "assumptions":["matched complete outcomes","approximately exchangeable chronological blocks",
                           "fixed family and parameters","not prospective evidence"],"execution_authority":False}
    report["receipt"]=digest(report)
    return report


def alpha_half_life(windows, *, min_windows=8):
    """Fit positive prospective cohort means against elapsed calendar days.

    Abstains on incomplete, overlapping, nonpositive or non-decaying cohorts.
    Confidence interval is descriptive OLS under an iid log-error assumption.
    """
    integer(min_windows,6,1000)
    rows=tuple(windows)
    if not 1<=len(rows)<=1000:
        raise ValueError("window bounds")
    def withheld(reason):
        return {"status":"WITHHELD","reason":reason,"half_life_days":None,"execution_authority":False}
    if len(rows)<min_windows:
        return withheld("insufficient independent prospective windows")
    seen=set()
    previous=0
    x=[]; y=[]
    start=rows[0]["start_ns"]
    for row in rows:
        if set(row)!={"start_ns","end_ns","mean_excess_usd","observations","receipt","prospective_verified"}:
            raise ValueError("window schema")
        from .contracts import sha,NS_MAX
        sha(row["receipt"])
        integer(row["start_ns"],1,NS_MAX-1)
        integer(row["end_ns"],row["start_ns"]+1,NS_MAX)
        integer(row["observations"],1,1_000_000)
        if row["receipt"] in seen or row["start_ns"]<previous or row["prospective_verified"] is not True:
            return withheld("overlap, duplicate or unverified prospective custody")
        previous=row["end_ns"];seen.add(row["receipt"])
        value=finite_number(row["mean_excess_usd"],-1e9,1e9)
        if value<=0:
            return withheld("nonpositive cohort mean; exponential model not identified")
        x.append((row["start_ns"]-start)/86_400_000_000_000)
        y.append(math.log(value))
    import scipy.stats as stats
    fit=stats.linregress(x,y)
    if fit.slope>=0 or not math.isfinite(fit.stderr) or fit.rvalue**2<0.5:
        return withheld("no identifiable decline")
    critical=stats.t.ppf(.975,len(rows)-2)
    lo,hi=fit.slope-critical*fit.stderr,fit.slope+critical*fit.stderr
    if hi>=0:
        return withheld("slope uncertainty includes non-decay")
    report={"status":"DESCRIPTIVE_MODEL","half_life_days":-math.log(2)/fit.slope,
            "interval_days":[-math.log(2)/lo,-math.log(2)/hi],"r_squared":fit.rvalue**2,
            "window_root":digest(rows),"windows":len(rows),"execution_authority":False}
    report["receipt"]=digest(report)
    return report


def verified_alpha_half_life(signed_windows,public_key,*,min_windows=8):
    from .custody import verify_envelope
    windows=[verify_envelope(item,public_key,"prospective-alpha-window") for item in signed_windows]
    return alpha_half_life(windows,min_windows=min_windows)
