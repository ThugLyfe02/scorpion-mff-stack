"""Independent signed paper-order/fill reconciliation; no order submission."""
from __future__ import annotations
from decimal import Decimal,InvalidOperation
from institutional.evidence import digest
from .contracts import exact_keys,identifier,sha,integer,NS_MAX
from .custody import verify_envelope


def amount(value,*,positive=False):
    if not isinstance(value,str) or len(value)>40:
        raise ValueError("decimal string required")
    try:
        d=Decimal(value)
    except InvalidOperation as e: raise ValueError("invalid decimal") from e
    if not d.is_finite() or d<0 or (positive and d==0) or d>Decimal("1e12") or d.as_tuple().exponent<-12:
        raise ValueError("decimal outside contract")
    return d


def reconcile(intents,signed_export,public_key,*,expected_account,expected_campaign,now_ns,max_age_ns):
    p=verify_envelope(signed_export,public_key,"independent-paper-broker-export")
    exact_keys(p,{"account","campaign","mode","observed_ns","source_receipt","orders","fills","coverage_complete","intent_root"})
    if p["account"]!=expected_account or p["campaign"]!=expected_campaign or p["mode"]!="PAPER":
        raise PermissionError("wrong paper account/campaign")
    if p["coverage_complete"] is not True:
        raise ValueError("independent export coverage unconfirmed")
    sha(p["source_receipt"]);sha(expected_campaign)
    if sha(p["intent_root"])!=digest(intents): raise ValueError("intent journal root mismatch")
    integer(now_ns,1,NS_MAX);integer(max_age_ns,1,NS_MAX)
    integer(p["observed_ns"],max(1,now_ns-max_age_ns),now_ns)
    if not 1<=len(intents)<=10000 or len(p["orders"])>10000 or len(p["fills"])>100000:
        raise ValueError("reconciliation bounds")
    expected={}
    for intent in intents:
        exact_keys(intent,{"client_id","symbol","side","quantity","submitted_ns","benchmark_price"})
        key=identifier(intent["client_id"]);identifier(intent["symbol"])
        if key in expected or intent["side"] not in {"BUY","SELL"}: raise ValueError("intent identity")
        amount(intent["quantity"],positive=True);amount(intent["benchmark_price"],positive=True)
        integer(intent["submitted_ns"],1,p["observed_ns"])
        expected[key]=intent
    orders={}
    for o in p["orders"]:
        exact_keys(o,{"client_id","broker_id","symbol","side","quantity","filled_quantity","status"})
        key=identifier(o["client_id"]);identifier(o["broker_id"])
        if key not in expected or key in orders: raise ValueError("unexpected or duplicate broker order")
        i=expected[key]
        if (o["symbol"],o["side"],amount(o["quantity"],positive=True))!=(i["symbol"],i["side"],amount(i["quantity"],positive=True)):
            raise ValueError("broker intent mismatch")
        if o["status"] not in {"FILLED","CANCELED","EXPIRED","REJECTED"}:
            raise ValueError("nonterminal broker order")
        orders[key]=o
    if set(orders)!=set(expected) or len({o["broker_id"] for o in orders.values()})!=len(orders):
        raise ValueError("missing or duplicate broker order identity")
    by_broker={o["broker_id"]:key for key,o in orders.items()}
    grouped={key:[] for key in expected}
    ids=set()
    for f in p["fills"]:
        exact_keys(f,{"fill_id","broker_id","symbol","side","quantity","price","fee","execution_ns"})
        identifier(f["fill_id"])
        if f["fill_id"] in ids or f["broker_id"] not in by_broker: raise ValueError("unexpected or duplicate fill")
        ids.add(f["fill_id"])
        key=by_broker[f["broker_id"]];i=expected[key]
        if (f["symbol"],f["side"])!=(i["symbol"],i["side"]): raise ValueError("fill instrument/side mismatch")
        integer(f["execution_ns"],i["submitted_ns"],p["observed_ns"])
        grouped[key].append((amount(f["quantity"],positive=True),amount(f["price"],positive=True),amount(f["fee"])))
    reports=[]
    for key,i in expected.items():
        o=orders[key];fills=grouped[key];qty=sum((f[0] for f in fills),Decimal(0))
        requested=amount(i["quantity"],positive=True);declared=amount(o["filled_quantity"])
        if qty!=declared or qty>requested or (o["status"]=="FILLED" and qty!=requested) or (o["status"]=="REJECTED" and qty!=0):
            raise ValueError("reconciled quantity/state mismatch")
        signed_cost=sum((q*(price-amount(i["benchmark_price"],positive=True))*(1 if i["side"]=="BUY" else -1)+fee
                         for q,price,fee in fills),Decimal(0))
        reports.append({"client_id":key,"filled_quantity":str(qty),"cost_vs_benchmark":str(signed_cost),"status":o["status"]})
    result={"authority":"RESEARCH_ONLY","paper_account":expected_account,"campaign":expected_campaign,
            "independent_export":p["source_receipt"],"reconciled_orders":reports,"fills":len(ids),
            "operator_signature_verified":True,"provider_signature_verified":False,"execution_authority":False}
    result["receipt"]=digest(result)
    return result
