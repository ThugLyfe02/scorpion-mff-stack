"""Quote-bounded implied-vol calibration and independent margin evidence.

Models European prices; never infer actual exchange portfolio margin.
"""
from __future__ import annotations
import math
from .risk import european
from .contracts import exact_keys, finite_number, identifier, integer, NS_MAX, sha
from institutional.evidence import digest


def implied_vol(price,spot,strike,years,rate,dividend,right):
    price=finite_number(price,0,1e9)
    if not 0<years<=30:
        raise ValueError("positive expiry required")
    lo,hi=1e-6,10.
    low=european(spot,strike,years,lo,rate,dividend,right)["value"]
    high=european(spot,strike,years,hi,rate,dividend,right)["value"]
    if not low<=price<=high:
        raise ValueError("market mark outside supported no-arbitrage model bounds")
    for _ in range(100):
        mid=(lo+hi)/2
        if european(spot,strike,years,mid,rate,dividend,right)["value"]<price:
            lo=mid
        else: hi=mid
    iv=(lo+hi)/2
    if abs(european(spot,strike,years,iv,rate,dividend,right)["value"]-price)>max(1e-8,price*1e-8):
        raise ValueError("implied-vol solver disagreement")
    return iv


def fit_quotes(quotes,*,as_of_ns,max_age_ns):
    integer(as_of_ns,1,NS_MAX)
    integer(max_age_ns,1,NS_MAX)
    rows=tuple(quotes)
    if not 1<=len(rows)<=10000: raise ValueError("surface budget")
    results=[]
    seen=set()
    for q in rows:
        exact_keys(q,{"instrument","underlying","spot","strike","years","rate","dividend","right",
                      "bid","ask","event_ns","available_ns","evidence"})
        identifier(q["instrument"]);identifier(q["underlying"]);sha(q["evidence"])
        if q["instrument"] in seen: raise ValueError("duplicate calibration instrument")
        seen.add(q["instrument"])
        integer(q["event_ns"],1,as_of_ns)
        integer(q["available_ns"],q["event_ns"],as_of_ns)
        if as_of_ns-q["event_ns"]>max_age_ns:
            raise ValueError("stale calibration quote")
        bid=finite_number(q["bid"],0,1e9)
        ask=finite_number(q["ask"],bid,1e9)
        args=[q[x] for x in ("spot","strike","years","rate","dividend","right")]
        try:
            vols=[implied_vol(mark,*args) for mark in (bid,(bid+ask)/2,ask)]
            results.append({"instrument":q["instrument"],"status":"QUOTE_BOUNDED",
                            "iv_bid":vols[0],"iv_mid":vols[1],"iv_ask":vols[2],"evidence":q["evidence"]})
        except ValueError:
            results.append({"instrument":q["instrument"],"status":"WITHHELD_MODEL_BOUND","evidence":q["evidence"]})
    report={"as_of_ns":as_of_ns,"observations":results,"input_root":digest(rows),"surface_interpolation_verified":False,
            "exchange_margin_verified":False,"authority":"RESEARCH_ONLY","execution_authority":False}
    report["receipt"]=digest(report)
    return report


def margin_comparison(model_report, evidence, public_key, *, expected_account, now_ns, max_age_ns):
    """Independent signed paper-broker margin observation; compare, not override."""
    from .custody import verify_envelope
    if digest({k:v for k,v in model_report.items() if k!="receipt"})!=sha(model_report["receipt"]):
        raise ValueError("model report integrity failure")
    payload=verify_envelope(evidence,public_key,"paper-margin-observation")
    exact_keys(payload,{"account","portfolio","mode","observed_ns","initial_usd","maintenance_usd","source_receipt"})
    if payload["account"]!=expected_account or payload["mode"]!="PAPER":
        raise PermissionError("paper account scope mismatch")
    if payload["portfolio"]!=model_report["portfolio"]:
        raise ValueError("portfolio identity mismatch")
    sha(payload["source_receipt"])
    integer(now_ns,1,NS_MAX);integer(max_age_ns,1,NS_MAX)
    integer(payload["observed_ns"],max(1,now_ns-max_age_ns),now_ns)
    initial=finite_number(payload["initial_usd"],0,1e12)
    maintenance=finite_number(payload["maintenance_usd"],0,1e12)
    return {"broker_observed_initial_usd":initial,"broker_observed_maintenance_usd":maintenance,
            "model_worst_scenario_loss_usd":model_report["worst_scenario_loss_usd"],
            "exchange_margin_formula_verified":False,"execution_authority":False}
