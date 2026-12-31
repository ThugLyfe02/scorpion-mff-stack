"""Deterministic budgeted research planning, not an experiment launcher."""
from __future__ import annotations
from .contracts import integer,identifier,sha,exact_keys
from .frontier import seal

def allocate(requests,*,cost_budget,compute_budget):
    """Exact 0/1 two-resource optimization over bounded, operator-supplied utility units.

    Utility is a declared research priority, never predicted alpha or financial return.
    Evidence roots and conflict groups prevent duplicate enrollment in one plan.
    """
    integer(cost_budget,0,1000);integer(compute_budget,0,1000)
    requests=tuple(requests)
    if not 1<=len(requests)<=100:raise ValueError("allocation scope")
    if (cost_budget+1)*(compute_budget+1)*len(requests)>2_000_000:raise ValueError("allocation state budget")
    groups={};names=set();evidence=set()
    for r in requests:
        exact_keys(r,{"id","conflict_group","evidence","cost_units","compute_units","utility_units","eligible"})
        name=identifier(r["id"]);group=identifier(r["conflict_group"]);proof=sha(r["evidence"])
        if name in names or proof in evidence:raise ValueError("duplicate research identity/evidence")
        names.add(name);evidence.add(proof)
        integer(r["cost_units"],0,1000);integer(r["compute_units"],1,1000);integer(r["utility_units"],0,1000000)
        if type(r["eligible"]) is not bool:raise ValueError("eligibility")
        if r["eligible"]:groups.setdefault(group,[]).append(r)
    states={(0,0):(0,())}
    for group,items in sorted(groups.items()):
        updated=dict(states)
        for (c,t),(u,n) in states.items():
            for r in sorted(items,key=lambda x:x["id"]):
                key=(c+r["cost_units"],t+r["compute_units"])
                if key[0]>cost_budget or key[1]>compute_budget:continue
                proposal=(u+r["utility_units"],tuple(sorted((*n,r["id"]))))
                incumbent=updated.get(key)
                if incumbent is None or proposal[0]>incumbent[0] or (proposal[0]==incumbent[0] and proposal[1]<incumbent[1]):
                    updated[key]=proposal
        states=updated
    (c,t),(u,n)=min(states.items(),key=lambda item:(-item[1][0],sum(item[0]),item[0],item[1][1]))
    return seal({"kind":"research-capital-allocation","selected":list(n),"cost_units":c,"compute_units":t,"utility_units":u,
                 "cost_budget":cost_budget,"compute_budget":compute_budget,"launch_authority":False,
                 "utility_semantics":"operator-declared research priority; not predicted return"})

def allocate_from_memory(memory,requests,*,cutoff_ns,cost_budget,compute_budget):
    """An observed, unquarantined subject is necessary, never sufficient, to schedule."""
    eligible=[]
    snapshots=[]
    for request in requests:
        snapshot=memory.snapshot(request["evidence"],cutoff_ns)
        snapshots.append(snapshot["receipt"])
        eligible.append({**request,"eligible":request["eligible"] is True and snapshot["status"]=="OBSERVED"})
    report=allocate(eligible,cost_budget=cost_budget,compute_budget=compute_budget)
    from institutional.evidence import digest
    return seal({**{k:v for k,v in report.items() if k not in {"receipt","execution_authority"}},
                 "memory_snapshots":digest(snapshots),"cutoff_ns":cutoff_ns})
