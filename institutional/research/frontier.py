"""Causal research diagnostics. All outputs are observations, never trading permissions."""
from __future__ import annotations
from collections import defaultdict, deque
from dataclasses import asdict,replace
from itertools import combinations
import math
import statistics
from institutional.evidence import digest
from .contracts import integer,finite_number,NS_MAX
from .replay import Replay
from .tournament import opportunities,score
from .dependencies import correlation


def seal(body):
    return {**body,"execution_authority":False,"receipt":digest({**body,"execution_authority":False})}


def counterfactual_atlas(rows,stream,candidate,protocol):
    """Match the same chronological training cases; fixed variants, no hindsight selection."""
    base=opportunities(rows,stream,protocol,protocol.start_ns,protocol.split_ns,candidate.lookback)
    slow=opportunities(rows,stream,replace(protocol,latency_ns=protocol.grid_ns),
                       protocol.start_ns,protocol.split_ns,candidate.lookback)
    variants={"fixed_latency":(slow,1),"triple_fee":(base,3)}
    if protocol.latency_ns<protocol.grid_ns:
        variants["fixed_later_exit"]=(opportunities(rows,stream,protocol,protocol.start_ns,protocol.split_ns,
                                                   candidate.lookback,exit_grids=2),1)
    _,normal=score(candidate,base,protocol,1)
    comparisons={}
    for name,(cases,fee) in variants.items():
        _,alt=score(candidate,cases,protocol,fee)
        matched=[];unresolved=0;abstentions=0
        for a,b in zip(normal,alt,strict=True):
            if a["decision_ns"]!=b["decision_ns"]:raise ValueError("unmatched comparison")
            if a["state"]=="abstain" and b["state"]=="abstain":
                abstentions+=1;continue
            if a["pnl"] is None or b["pnl"] is None:
                unresolved+=1;continue
            matched.append({"decision_ns":a["decision_ns"],"baseline":a["pnl"],"alternative":b["pnl"],
                            "delta":b["pnl"]-a["pnl"]})
        comparisons[name]={"matched":len(matched),"unresolved":unresolved,"abstentions":abstentions,
                           "delta_usd":math.fsum(x["delta"] for x in matched) if matched and not unresolved else None,
                           "paired_observed_delta_usd":math.fsum(x["delta"] for x in matched),
                           "case_root":digest(matched)}
    return seal({"kind":"execution-counterfactual-atlas","candidate":digest(asdict(candidate)),
                 "partition":"TRAIN_ONLY","cases":len(normal),"comparisons":comparisons,
                 "broker_evidence":False,"causal_claim":False})


def interaction_observatory(rows,stream,candidates,protocol):
    """Matched P&L dependence, abstention and conflict measured on training only."""
    candidates=tuple(candidates)
    if not 1<=len(candidates)<=10000:raise ValueError("candidate budget")
    # A deterministic, predeclared cohort (not the highest performers).
    cohort=sorted(candidates,key=lambda c:c.name)[:32]
    cases=opportunities(rows,stream,protocol,protocol.start_ns,protocol.split_ns,max(c.lookback for c in cohort))
    if len(cases)*len(cohort)**2>3_000_000:
        return seal({"kind":"alpha-interaction","status":"WITHHELD_BUDGET","partition":"TRAIN_ONLY","edges":[]})
    from .tournament import direction
    matrix={}
    signals={}
    for c in cohort:
        _,outcomes=score(c,cases,protocol,3)
        matrix[c.name]=[r["pnl"] for r in outcomes]
        signals[c.name]=[direction(c,h) if h else 0 for _,h,_ in cases]
    edges=[]
    for a,b in combinations(cohort,2):
        x,y=matrix[a.name],matrix[b.name]
        pairs=[(u,v) for u,v in zip(x,y,strict=True) if u is not None and v is not None]
        both=[(u,v) for u,v in zip(signals[a.name],signals[b.name],strict=True) if u and v]
        # Equal-weight portfolio is a diagnostic, not a recommendation.
        edges.append({"a":a.name,"b":b.name,"paired":len(pairs),"missing":len(cases)-len(pairs),
                      "joint_signals":len(both),"opposite_signals":sum(u!=v for u,v in both),
                      "pnl_correlation":correlation([u for u,v in pairs],[v for u,v in pairs]) if len(pairs)>=5 else None,
                      "portfolio_variance":statistics.variance([(u+v)/2 for u,v in pairs]) if len(pairs)>=5 else None})
    return seal({"kind":"alpha-interaction","status":"DIAGNOSTIC","partition":"TRAIN_ONLY","cases":len(cases),
                 "cohort_root":digest([asdict(c) for c in cohort]),"excluded_candidates":len(candidates)-len(cohort),
                 "edges":edges,"portfolio_qualification":False})


def market_panel(rows,streams,cutoffs,*,max_age_ns,window=10):
    """Causal volatility regimes and aligned cross-asset liquidity observations."""
    streams,cutoffs=tuple(streams),tuple(cutoffs)
    integer(window,3,1000)
    if not 1<=len(streams)<=32 or len(set(streams))!=len(streams) or not 1<=len(cutoffs)<=100000:
        raise ValueError("panel scope")
    if len(cutoffs)*len(streams)>100000 or any(a>=b for a,b in zip(cutoffs,cutoffs[1:])):
        raise ValueError("panel budget/clock")
    replay=Replay(rows)
    history={s:deque(maxlen=window) for s in streams}
    previous={};regimes=defaultdict(lambda:defaultdict(int));transitions=defaultdict(lambda:defaultdict(int))
    last_regime={};spread_changes={s:{} for s in streams};withdrawals=defaultdict(int)
    snapshots=[]
    for cutoff,panel in replay.panel(streams,cutoffs,max_age_ns):
        observation=[]
        for s,book in panel.items():
            q=book.quote
            if q is None:
                history[s].clear();previous.pop(s,None);last_regime.pop(s,None)
                withdrawals[s]+=1;observation.append([list(s),book.reason]);continue
            mid=q.midpoint
            spread=(q.ask_nano-q.bid_nano)/mid/1e9*10000
            depth=q.bid_size+q.ask_size
            old=previous.get(s)
            label="WARMUP";vol=None
            if old:
                r=math.log(mid/old[0])
                spread_changes[s][cutoff]=spread-old[1]
                # Classify against strictly previous returns, not current/future fit.
                if len(history[s])==window:
                    vol=statistics.stdev(history[s])
                    threshold=max(vol,1e-9)
                    label="SHOCK" if abs(r)>3*threshold else "ELEVATED" if abs(r)>threshold else "QUIET"
                history[s].append(r)
            previous[s]=(mid,spread)
            regimes[s][label]+=1
            if s in last_regime:transitions[s][last_regime[s]+":"+label]+=1
            last_regime[s]=label
            observation.append([list(s),q.proof,spread,depth,label,vol])
        snapshots.append(digest([cutoff,observation]))
    edges=[]
    for a,b in combinations(streams,2):
        x,y=spread_changes[a],spread_changes[b]
        # Both lags are explicitly diagnostic: no causal transmission claim.
        lags=[]
        for lag in (-1,0,1):
            pairs=[(x[t],y[cutoffs[i+lag]]) for i,t in enumerate(cutoffs)
                   if 0<=i+lag<len(cutoffs) and t in x and cutoffs[i+lag] in y]
            lags.append({"lag_steps":lag,"pairs":len(pairs),
                         "spread_change_correlation":correlation([u for u,v in pairs],[v for u,v in pairs]) if len(pairs)>=5 else None})
        edges.append({"a":list(a),"b":list(b),"lags":lags})
    return seal({"kind":"market-regime-liquidity","partition":"TRAIN_ONLY","grid_root":digest(cutoffs),
                 "observation_root":digest(snapshots),"window":window,"streams":[{"stream":list(s),
                 "regimes":dict(regimes[s]),"transitions":dict(transitions[s]),"unavailable":withdrawals[s]} for s in streams],
                 "liquidity_edges":edges,"causal_claim":False})
