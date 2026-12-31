"""Conservative European surface diagnostics: observed nodes only, no execution."""
from __future__ import annotations
from collections import defaultdict
from math import exp, log, sqrt
from bisect import bisect_left
from institutional.evidence import digest
from .calibration import fit_quotes
from .contracts import finite_number, sha


def calibrate(quotes, *, as_of_ns, max_age_ns):
    quotes=tuple(quotes)
    fit=fit_quotes(quotes,as_of_ns=as_of_ns,max_age_ns=max_age_ns)
    groups=defaultdict(list)
    errors=[]
    for q,obs in zip(quotes,fit["observations"],strict=True):
        if obs["status"]!="QUOTE_BOUNDED":
            errors.append((q["instrument"],"MODEL_BOUND"))
            continue
        groups[(q["underlying"],q["years"])].append((q,obs))
    slices=[]
    for (underlying,t),rows in sorted(groups.items()):
        base=rows[0][0]
        if any((q["spot"],q["rate"],q["dividend"])!=(base["spot"],base["rate"],base["dividend"]) for q,_ in rows):
            errors.append((underlying,"INCONSISTENT_CARRY"))
            continue
        forward=base["spot"]*exp((base["rate"]-base["dividend"])*t)
        discount=exp(-base["rate"]*t)
        strikes=defaultdict(dict)
        for q,o in rows:
            right=q["right"]
            if right in strikes[q["strike"]]:
                raise ValueError("duplicate strike/right")
            strikes[q["strike"]][right]=(q,o)
        nodes=[]
        for k,rights in sorted(strikes.items()):
            parity=discount*(forward-k)
            intervals=[]
            for right,(q,o) in rights.items():
                shift=parity if right=="PUT" else 0
                intervals.append((q["bid"]+shift,q["ask"]+shift,o))
            bid=max(i[0] for i in intervals);ask=min(i[1] for i in intervals)
            if bid>ask+1e-8:
                errors.append((underlying,"PARITY_INTERVAL"))
                continue
            # Prefer liquid out-of-the-money option; no blended invalid price.
            q,o=rights.get("PUT" if k<forward else "CALL",next(iter(rights.values())))
            nodes.append({"strike":k,"log_moneyness":log(k/forward),"call_bid":bid,"call_ask":ask,
                          "call_mid":(bid+ask)/2,"w_bid":t*o["iv_bid"]**2,
                          "w_mid":t*o["iv_mid"]**2,"w_ask":t*o["iv_ask"]**2,
                          "source":q["evidence"]})
        if len(nodes)<3:
            errors.append((underlying,"INSUFFICIENT_STRIKES"))
        slopes=[]
        for a,b in zip(nodes,nodes[1:]):
            slope=(b["call_mid"]-a["call_mid"])/(b["strike"]-a["strike"])
            slopes.append(slope)
            if not -discount-1e-8<=slope<=1e-8:
                errors.append((underlying,"VERTICAL_SPREAD_MID"))
        if any(a>b+1e-8 for a,b in zip(slopes,slopes[1:])):
            errors.append((underlying,"BUTTERFLY_MID"))
        slices.append({"underlying":underlying,"years":t,"forward":forward,"spot":base["spot"],
                       "rate":base["rate"],"dividend":base["dividend"],"nodes":nodes})
    for a,b in zip(slices,slices[1:]):
        if a["underlying"]!=b["underlying"]:continue
        # Calendar comparisons are diagnostic, not a guarantee over unobserved strikes.
        if (a["spot"],a["rate"],a["dividend"])!=(b["spot"],b["rate"],b["dividend"]):
            errors.append((a["underlying"],"INCONSISTENT_CALENDAR_CARRY"))
            continue
        matches=0
        for x in a["nodes"]:
            for y in b["nodes"]:
                if abs(x["log_moneyness"]-y["log_moneyness"])<=1e-10:
                    matches+=1
                    if x["w_mid"]>y["w_mid"]+1e-10:
                        errors.append((a["underlying"],"CALENDAR_MID"))
        if not matches:errors.append((a["underlying"],"UNMATCHED_CALENDAR_NODES"))
    report={"as_of_ns":as_of_ns,"input_root":fit["input_root"],"slices":slices,"violations":errors,
            "observed_node_checks_pass":bool(slices) and not errors,"global_no_arbitrage_verified":False,
            "execution_authority":False}
    report["receipt"]=digest(report)
    return report


def interpolate(report, *, underlying, years, log_moneyness):
    if digest({k:v for k,v in report.items() if k!="receipt"})!=sha(report["receipt"]):
        raise ValueError("surface receipt mismatch")
    if not report["observed_node_checks_pass"]:
        raise PermissionError("surface withheld")
    finite_number(log_moneyness,-20,20)
    matches=[s for s in report["slices"] if s["underlying"]==underlying and s["years"]==years]
    if len(matches)!=1:raise ValueError("unobserved expiry; no extrapolation")
    nodes=matches[0]["nodes"]
    xs=[n["log_moneyness"] for n in nodes]
    i=bisect_left(xs,log_moneyness)
    if i<len(xs) and xs[i]==log_moneyness:
        a=b=nodes[i];weight=0.
    elif i==0 or i==len(xs):
        raise ValueError("outside observed strike support")
    else:
        a,b=nodes[i-1:i+1];weight=(log_moneyness-xs[i-1])/(xs[i]-xs[i-1])
    vols={f"iv_{k}":sqrt(((1-weight)*a[f"w_{k}"]+weight*b[f"w_{k}"])/years) for k in ("bid","mid","ask")}
    return {**vols,"surface":report["receipt"],"method":"linear-total-variance-diagnostic",
            "tradable_quote":False,"global_no_arbitrage_verified":False,"execution_authority":False}
