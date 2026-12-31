"""Adaptive paper-execution statistics from independently reconciled signed exports."""
from __future__ import annotations
from decimal import Decimal
from collections import defaultdict
from .broker_evidence import amount,reconcile
from .frontier import seal
from .contracts import integer,sha,NS_MAX
from institutional.evidence import digest

def calibrate(intents,signed_export,broker_key,*,account,campaign,now_ns,max_age_ns):
    result=reconcile(intents,signed_export,broker_key,expected_account=account,expected_campaign=campaign,
                     now_ns=now_ns,max_age_ns=max_age_ns)
    by_id={i["client_id"]:i for i in intents}
    samples=defaultdict(list)
    for o in result["reconciled_orders"]:
        i=by_id[o["client_id"]];qty=amount(o["filled_quantity"]);requested=amount(i["quantity"],positive=True)
        cost=Decimal(o["cost_vs_benchmark"])
        samples[(i["symbol"],i["side"])].append((qty,requested,cost,amount(i["benchmark_price"],positive=True)))
    groups=[]
    for (sym,side),values in sorted(samples.items()):
        costs=sorted(cost/(qty*price)*10000 for qty,_,cost,price in values if qty>0)
        n=len(costs)
        # Empirical upper quantile, not a confidence interval or guaranteed bound.
        q90=costs[(9*n+9)//10-1] if n>=10 else None
        groups.append({"symbol":sym,"side":side,"orders":len(values),"orders_with_fills":n,
                       "filled_quantity":str(sum(v[0] for v in values)), "requested_quantity":str(sum(v[1] for v in values)),
                       "filled_fraction":str(sum(v[0] for v in values)/sum(v[1] for v in values)),
                       "median_cost_bps":str((costs[(n-1)//2]+costs[n//2])/2) if n else None,
                       "empirical_p90_cost_bps":str(q90) if q90 is not None else None,
                       "status":"PAPER_DIAGNOSTIC" if n>=10 else "WITHHELD_SMALL_SAMPLE"})
    return seal({"kind":"paper-calibration","campaign":campaign,"account_scope":digest(account),
                 "reconciliation":result["receipt"],"groups":groups,"fills":result["fills"],
                 "provider_signature_verified":False,"live_transfer_verified":False,
                 "multiplier_normalized":False,"cost_units":"broker-reconciled benchmark price units"})


def adaptive_history(memory,*,account,symbol,side,cutoff_ns,min_campaigns=3):
    """Pool independently reviewed paper cohorts; quarantine and future evidence excluded.

    Each campaign contributes at most one calibration report. The upper envelope
    of empirical cohort P90s is a sensitivity diagnostic, not a live cost bound.
    """
    integer(cutoff_ns,1,NS_MAX);integer(min_campaigns,2,100)
    from contextlib import closing
    import json
    from .intelligence_memory import verify_report
    from .contracts import identifier
    identifier(symbol)
    if side not in {"BUY","SELL"}:raise ValueError("side")
    with closing(memory.connect()) as db:
        db.execute("BEGIN")
        rows=db.execute("SELECT kind,subject,body FROM memory WHERE known_ns<=? ORDER BY seq",(cutoff_ns,)).fetchall()
    status={};reports={}
    for kind,subject,raw in rows:
        if kind=="campaign":status[subject]="OBSERVED"
        elif kind=="quarantine":status[subject]="QUARANTINED"
        elif kind=="release":status[subject]="OBSERVED"
        elif kind=="paper-calibration":
            body=json.loads(raw);report=body["report"];verify_report(report)
            if report["account_scope"]==digest(account):
                # Multiple observations of one campaign are not independent trials.
                reports[subject]=report
    cohorts=[]
    for subject,report in sorted(reports.items()):
        if status.get(subject)!="OBSERVED":continue
        for g in report["groups"]:
            if (g["symbol"],g["side"])==(symbol,side):
                cohorts.append((report["receipt"],g))
    qty=sum((Decimal(g["filled_quantity"]) for _,g in cohorts),Decimal(0))
    requested=sum((Decimal(g["requested_quantity"]) for _,g in cohorts),Decimal(0))
    qualified=[Decimal(g["empirical_p90_cost_bps"]) for _,g in cohorts if g["empirical_p90_cost_bps"] is not None]
    return seal({"kind":"adaptive-paper-calibration","account_scope":digest(account),"symbol":symbol,"side":side,
                 "cutoff_ns":cutoff_ns,"campaigns":len(cohorts),"cohort_root":digest([r for r,_ in cohorts]),
                 "pooled_filled_fraction":str(qty/requested) if requested else None,
                 "empirical_p90_upper_envelope":str(max(qualified)) if len(qualified)>=min_campaigns else None,
                 "live_transfer_verified":False})
